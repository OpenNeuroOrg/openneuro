import json
import os
from unittest.mock import Mock

import falcon
import pygit2
import pytest
from github import GithubException

import datalad_service.tasks.publish


def test_get_dataset(client):
    doc = {'accession_number': 'ds000001'}

    response = client.simulate_get('/datasets/{}'.format('ds000001'))
    result_doc = json.loads(response.content)

    assert doc == result_doc
    assert response.status == falcon.HTTP_OK


def test_get_dataset_404(client):
    response = client.simulate_get('/datasets/dsdoesntexist')
    assert response.status == falcon.HTTP_NOT_FOUND


def test_create_dataset_duplicate(client, datalad_store):
    ds_id = 'ds000003'
    first_response = client.simulate_post(f'/datasets/{ds_id}')
    assert first_response.status == falcon.HTTP_OK
    second_response = client.simulate_post(f'/datasets/{ds_id}')
    assert second_response.status == falcon.HTTP_CONFLICT


@pytest.fixture
def exported_dataset(new_dataset, monkeypatch):
    """A dataset with a GitHub remote and S3 deletion mocked."""
    pygit2.Repository(new_dataset.path).remotes.create(
        'github', 'ssh://git@github.com/OpenNeuroDatasets/test.git'
    )
    monkeypatch.setattr(datalad_service.tasks.publish, 'delete_s3_sibling', Mock())
    return new_dataset


def test_delete_dataset(client, exported_dataset, monkeypatch):
    ds_id = os.path.basename(exported_dataset.path)
    repo = Mock()
    repo.name = ds_id
    github = Mock()
    github.return_value.get_organization.return_value.get_repos.return_value = [repo]
    monkeypatch.setattr(datalad_service.tasks.publish, 'Github', github)

    response = client.simulate_delete(f'/datasets/{ds_id}')

    assert response.status == falcon.HTTP_OK
    repo.delete.assert_called_once_with()
    assert not os.path.exists(exported_dataset.path)


@pytest.mark.parametrize(
    'get_organization',
    [
        # Token or organization is not configured
        Mock(side_effect=AssertionError),
        # GitHub responds with an error
        Mock(side_effect=GithubException(503)),
        # GitHub cannot be reached
        Mock(side_effect=ConnectionError),
        # The repo does not exist on GitHub
        Mock(return_value=Mock(get_repos=Mock(return_value=[]))),
    ],
    ids=['not_configured', 'github_error', 'connection_error', 'missing_repo'],
)
def test_delete_dataset_github_failure(
    client, exported_dataset, monkeypatch, get_organization
):
    """The dataset is still deleted if the GitHub repo can't be."""
    ds_id = os.path.basename(exported_dataset.path)
    github = Mock()
    github.return_value.get_organization = get_organization
    monkeypatch.setattr(datalad_service.tasks.publish, 'Github', github)

    response = client.simulate_delete(f'/datasets/{ds_id}')

    assert response.status == falcon.HTTP_OK
    datalad_service.tasks.publish.delete_s3_sibling.assert_called_once_with(ds_id)
    assert not os.path.exists(exported_dataset.path)
