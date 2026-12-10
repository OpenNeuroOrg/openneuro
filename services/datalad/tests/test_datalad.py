"""Test DataLad tasks."""

import os
import uuid

import falcon
import pytest
import pygit2
from datalad.api import Dataset

from datalad_service.common.annex import init_annex
from datalad_service.common.git import OpenNeuroGitError, git_commit
from datalad_service.datalad import DataladStore
from datalad_service.tasks.dataset import create_dataset, delete_dataset


async def test_create_dataset(datalad_store):
    ds_id = 'ds000002'
    author = pygit2.Signature('test author', 'test@example.com')
    ds_path = os.path.join(datalad_store.annex_path, ds_id)
    await create_dataset(ds_path, author)
    ds = Dataset(os.path.join(datalad_store.annex_path, ds_id))
    assert ds.repo is not None
    # Verify the dataset is created with datalad config
    assert ds.id is not None
    assert len(ds.id) == 36
    try:
        uuid.UUID(ds.id, version=4)
    except ValueError:
        assert False, 'dataset datalad id is not a valid uuid4'


async def test_create_dataset_master(datalad_store):
    ds_id = 'ds000025'
    ds_path = os.path.join(datalad_store.annex_path, ds_id)
    repo = pygit2.init_repository(ds_path, False, initial_head='master')
    # Create an empty commit
    tree = repo.index.write_tree()
    test_author = pygit2.Signature('Test User', 'test@example.com')
    repo.create_commit('refs/heads/master', test_author, test_author, 'test', tree, [])
    # Setup empty annex
    init_annex(ds_path)
    ds = Dataset(ds_path)
    assert ds.repo is not None
    # Create a new commit
    file_path = os.path.join(ds.path, 'LICENSE')
    with open(file_path, 'w') as fd:
        fd.write("""MIT""")
    await git_commit(repo, ['LICENSE'])
    # Verify the branch is now set to main
    assert ds.repo.get_active_branch() == 'main'


async def test_create_dataset_unusual_default_branch(datalad_store):
    ds_id = 'ds000026'
    author = pygit2.Signature('test author', 'test@example.com')
    ds_path = os.path.join(datalad_store.annex_path, ds_id)
    # Create dataset will commit data and this should fail since HEAD is something 'unusual'
    # (such as the git-annex branch as a plausible example)
    with pytest.raises(OpenNeuroGitError) as e:
        await create_dataset(ds_path, author, 'unusual')


async def test_delete_dataset(datalad_store, new_dataset):
    await delete_dataset(new_dataset.path)
    assert not os.path.exists(new_dataset.path)


async def test_commit_file(datalad_store, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    # Write some files into the dataset first
    file_path = os.path.join(new_dataset.path, 'LICENSE')
    with open(file_path, 'w') as fd:
        fd.write("""GPL""")
    await git_commit(pygit2.Repository(new_dataset.path), ['LICENSE'])
    dataset = Dataset(os.path.join(datalad_store.annex_path, ds_id))
    assert not dataset.repo.dirty


async def test_get_dataset_repo_opens_fresh_repository(tmp_path):
    store = DataladStore(str(tmp_path))
    ds_id = 'ds000099'
    ds_path = store.get_dataset_path(ds_id)
    pygit2.init_repository(ds_path, False, initial_head='main')

    repo_a = store.get_dataset_repo(ds_id)
    repo_b = store.get_dataset_repo(ds_id)
    assert repo_a is not repo_b

    await delete_dataset(ds_path)
    with pytest.raises(pygit2.GitError):
        store.get_dataset_repo(ds_id)


def test_missing_dataset_repo_returns_404(client):
    obj_resp = client.simulate_get(f'/datasets/ds999999/objects/{"0" * 40}')
    assert obj_resp.status == falcon.HTTP_NOT_FOUND

    annex_head = client.simulate_head('/datasets/ds999999/annex/SHA256E-s10--abcd')
    assert annex_head.status == falcon.HTTP_NOT_FOUND

    annex_get = client.simulate_get('/datasets/ds999999/annex/SHA256E-s10--abcd')
    assert annex_get.status == falcon.HTTP_NOT_FOUND
