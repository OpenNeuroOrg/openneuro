import asyncio
from pathlib import Path
import json
import logging
import math
import re

import requests

from datalad_service.config import GRAPHQL_ENDPOINT
from datalad_service.broker import broker
from datalad_service.common.redis import redis_client
from datalad_service.common.openneuro import generate_service_token

logger = logging.getLogger('datalad_service.' + __name__)

DENO_VALIDATOR_VERSION = '3.1.0'

DENO_METADATA = {'validator': 'schema', 'version': DENO_VALIDATOR_VERSION}

# Set 90 minute timeout (taskiq task limit is 2 hours)
VALIDATOR_TIMEOUT = 90 * 60


def escape_ansi(text):
    ansi_escape = re.compile(r'(?:\x1B[@-_]|[\x80-\x9F])[0-?]*[ -/]*[@-~]')
    return ansi_escape.sub('', text)


async def run_and_decode(args, logger, timeout=VALIDATOR_TIMEOUT):
    """Run a subprocess and return the JSON output."""
    process = await asyncio.create_subprocess_exec(
        *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
    )
    # Retrieve what we can from the process
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=timeout)
    except TimeoutError:
        logger.error('Validator process timed out after %s seconds', timeout)
        process.kill()
        await process.wait()
        return None

    # If we have a whole JSON document from stdout, then return it
    # Otherwise, log the error and return None
    try:
        return json.loads(escape_ansi(stdout.decode('utf-8')))
    except json.decoder.JSONDecodeError as err:
        logger.exception(err)
        logger.info(stdout)
        logger.error(stderr)


async def validate_dataset_deno_call(
    dataset_path, ref, logger=logger, timeout=VALIDATOR_TIMEOUT
):
    """
    Synchronous dataset validation.

    Runs the deno bids-validator process.
    """
    # Sync to packages/openneuro-app/src/scripts/workers/schema.worker.ts
    config_path = Path(__file__).parent / 'assets' / 'validator-config.json'
    # Use an extended schema with datacite.yml allowed for now
    schema_path = Path(__file__).parent / 'assets' / 'schema-2.0.1-datacite.json'
    return await run_and_decode(
        [
            'deno',
            'run',
            '-A',
            f'jsr:@bids/validator@{DENO_VALIDATOR_VERSION}',
            '--config',
            str(config_path),
            '--json',
            dataset_path,
            '--preferredRemote',
            's3-PUBLIC',
            '--blacklistModalities',
            'micr',
            '--datasetTypes',
            'raw,derivative',
            '--git-ref',
            ref,
            '--schema',
            f'file://{str(schema_path)}',
        ],
        logger=logger,
        timeout=timeout,
    )


def sanitize_age(age):
    """Coerce age to a finite float or None.

    The bids-validator may produce non-numeric ages (e.g. "89+") that
    cannot be represented as a GraphQL Float.
    """
    if isinstance(age, (int, float)) and math.isfinite(age):
        return float(age)
    return None


def sanitize_subject_metadata(subject_metadata):
    """Sanitize subjectMetadata ages before sending to GraphQL."""
    if not subject_metadata:
        return subject_metadata
    return [{**s, 'age': sanitize_age(s.get('age'))} for s in subject_metadata]


def summary_mutation(dataset_id, ref, validator_output, validator_metadata):
    """
    Return the OpenNeuro mutation to update a dataset summary.
    """
    summary = validator_output['summary']
    summary['datasetId'] = dataset_id
    summary['subjectMetadata'] = sanitize_subject_metadata(
        summary.get('subjectMetadata'),
    )
    # Set the object id to the git sha256 ref
    summary['id'] = ref
    summary['validatorMetadata'] = validator_metadata
    return {
        'query': 'mutation ($summaryInput: SummaryInput!) { updateSummary(summary: $summaryInput) { id } }',
        'variables': {
            'summaryInput': summary,
        },
    }


def issues_mutation(dataset_id, ref, issues, validator_metadata):
    """
    Return the OpenNeuro mutation to update any validation issues.
    """
    # Workaround for bad "affects" values - drop them
    for issue in issues['issues']:
        if 'affects' in issue and not isinstance(issue['affects'], str):
            del issue['affects']
    validatorInput = {
        'datasetId': dataset_id,
        'id': ref,
        'issues': issues['issues'],
        'codeMessages': [
            {'code': key, 'message': value}
            for key, value in issues['codeMessages'].items()
        ],
        'validatorMetadata': validator_metadata,
    }
    return {
        'query': 'mutation ($issues: ValidatorInput!) { updateValidation(validation: $issues) }',
        'variables': {
            'issues': validatorInput,
        },
    }


@broker.task
async def validate_dataset(dataset_id, dataset_path, ref, cookies=None, user=''):
    # cookies is unused but kept so tasks enqueued by older workers still run
    headers = {'authorization': f'Bearer {generate_service_token(dataset_id)}'}
    async with redis_client() as client:
        lock = client.lock(f'validator-lock:{dataset_id}:{ref}', timeout=60 * 60 * 4)
        if await lock.acquire(blocking=False):
            try:
                # New schema validator second in case of issues
                validator_output_deno = await validate_dataset_deno_call(
                    dataset_path, ref
                )
                if validator_output_deno:
                    if 'issues' in validator_output_deno:
                        r = requests.post(
                            url=GRAPHQL_ENDPOINT,
                            json=issues_mutation(
                                dataset_id,
                                ref,
                                validator_output_deno['issues'],
                                DENO_METADATA,
                            ),
                            headers=headers,
                        )
                        if r.status_code != 200 or 'errors' in r.json():
                            raise Exception(r.text)
                    if 'summary' in validator_output_deno:
                        r = requests.post(
                            url=GRAPHQL_ENDPOINT,
                            json=summary_mutation(
                                dataset_id, ref, validator_output_deno, DENO_METADATA
                            ),
                            headers=headers,
                        )
                        if r.status_code != 200 or 'errors' in r.json():
                            raise Exception(r.text)
            finally:
                await lock.release()
