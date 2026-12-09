import aiofiles
import json
import os

import pygit2

from datalad_service.common.annex import edit_annexed_file
from datalad_service.common.git import git_commit, git_show_content


class InvalidDatasetDescription(ValueError):
    """The committed description is missing or cannot be edited."""


def edit_description(description, new_fields):
    updated = description.copy()
    updated.update(new_fields)
    return updated


async def update_description(store, dataset, description_fields, name=None, email=None):
    repo = store.get_dataset_repo(dataset)
    try:
        description_stream, _ = await git_show_content(repo, 'HEAD', 'dataset_description.json')
    except KeyError as exc:
        raise InvalidDatasetDescription(
            'Add dataset_description.json to the dataset before editing its metadata.'
        ) from exc
    except IsADirectoryError as exc:
        raise InvalidDatasetDescription(
            'Replace the dataset_description.json directory with a JSON file before editing its metadata.'
        ) from exc
    try:
        description = b''.join([chunk async for chunk in description_stream]).decode()
        description_json = json.loads(description)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise InvalidDatasetDescription(
            'Repair the invalid JSON in dataset_description.json before editing its metadata.'
        ) from exc
    if not isinstance(description_json, dict):
        raise InvalidDatasetDescription(
            'dataset_description.json must contain a JSON object before its metadata can be edited.'
        )
    if description_json.get('License') != 'CC0':
        description_fields = edit_description(description_fields, {'License': 'CC0'})
    if description_fields is not None and any(description_fields):
        updated = edit_description(description_json, description_fields)
        path = os.path.join(store.get_dataset_path(dataset), 'dataset_description.json')
        new_content = json.dumps(updated, indent=4, ensure_ascii=False)
        new_content += '\n'
        await edit_annexed_file(path, description, new_content)
        author = pygit2.Signature(name, email) if name and email else None
        await git_commit(repo, ['dataset_description.json'], author)
        return updated
    else:
        return description_json
