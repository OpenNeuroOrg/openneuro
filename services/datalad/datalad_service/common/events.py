import logging

import requests

from datalad_service.config import GRAPHQL_ENDPOINT

logger = logging.getLogger('datalad_service.' + __name__)

GIT_EVENT_TIMEOUT_SECONDS = 10


def log_git_event(dataset_id, commit, reference, token):
    """Log git event to API"""
    query = """
        mutation createGitEvent($datasetId: ID!, $reference: String!, $commit: String!) {
            createGitEvent(datasetId: $datasetId, reference: $reference, commit: $commit) {
                id
            }
        }
    """
    variables = {'datasetId': dataset_id, 'reference': reference, 'commit': commit}
    try:
        response = requests.post(
            GRAPHQL_ENDPOINT,
            json={'query': query, 'variables': variables},
            headers={'Authorization': f'Bearer {token}'},
            timeout=GIT_EVENT_TIMEOUT_SECONDS,
        )
        response.raise_for_status()
    except Exception as e:
        logger.warning('Error logging git event for %s: %s', dataset_id, e)
