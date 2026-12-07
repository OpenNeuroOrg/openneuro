import os
import falcon
from falcon import testing
import json
import pygit2
import pytest
from datalad.api import Dataset

from datalad_service.tasks.files import parse_s3_annex_url, target_path


class FileWrapper:
    def __init__(self, file_like, block_size=8192):
        self.file_like = file_like
        self.block_size = block_size

    def __getitem__(self, key):
        data = self.file_like.read(self.block_size)
        if data:
            return data

        raise IndexError


def test_get_file(client):
    ds_id = 'ds000001'
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/dataset_description.json', file_wrapper=FileWrapper
    )
    content_len = int(result.headers['content-length'])
    assert content_len == len(result.content)
    assert json.loads(result.content)['BIDSVersion'] == '1.0.2'


def test_get_file_extensionless(client):
    ds_id = 'ds000001'
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/dataset_description', file_wrapper=FileWrapper
    )
    content_len = int(result.headers['content-length'])
    assert content_len == len(result.content)
    print(result.content)
    assert json.loads(result.content)['BIDSVersion'] == '1.0.2'


def test_get_annexed_file(client):
    ds_id = 'ds000001'
    file_data = 'test image, please ignore'
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/data.nii.gz', body=file_data
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    assert response.status == falcon.HTTP_OK
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/data.nii.gz', file_wrapper=FileWrapper
    )
    content_len = int(result.headers['content-length'])
    assert content_len == len(result.content)
    assert result.content.decode() == file_data


def test_get_nested_annexed_file(client):
    # Test accessing a subdir annexed file in git history
    ds_id = 'ds000001'
    file_data = 'test image, please ignore'
    # Add it
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/sub-01:anat:data.nii.gz', body=file_data
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    commit = json.loads(response.content)['ref']
    assert response.status == falcon.HTTP_OK
    # Delete it
    response = client.simulate_delete(
        '/datasets/{}/files'.format(ds_id),
        body='{ "filenames": ["sub-01/anat/data.nii.gz"] }',
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    assert response.status == falcon.HTTP_OK
    # Get it
    result = client.simulate_get(
        f'/datasets/{ds_id}/snapshots/{commit}/files/sub-01:anat:data.nii.gz',
        file_wrapper=FileWrapper,
    )
    content_len = int(result.headers['content-length'])
    assert content_len == len(result.content)
    assert result.content.decode() == file_data


def test_get_annexed_file_nested(client):
    ds_id = 'ds000001'
    file_data = 'test image, please ignore'
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/sub-01:data.nii.gz', body=file_data
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    assert response.status == falcon.HTTP_OK
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/sub-01:data.nii.gz', file_wrapper=FileWrapper
    )
    content_len = int(result.headers['content-length'])
    assert content_len == len(result.content)
    assert result.content.decode() == file_data


def test_get_missing_file(client):
    ds_id = 'ds000001'
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/thisdoesnotexist.json', file_wrapper=FileWrapper
    )
    assert result.status == falcon.HTTP_NOT_FOUND


def test_get_directory_returns_not_found(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/sub-01:anat:sub-01_T1w.nii.gz',
        body='test image',
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(
        f'/datasets/{ds_id}/draft', params={'validate': 'false'}
    )
    assert response.status == falcon.HTTP_OK

    # Top-level directory
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/sub-01', file_wrapper=FileWrapper
    )
    assert result.status == falcon.HTTP_NOT_FOUND
    assert json.loads(result.content) == {'error': 'requested path is a directory'}

    # Nested directory
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/sub-01:anat', file_wrapper=FileWrapper
    )
    assert result.status == falcon.HTTP_NOT_FOUND
    assert json.loads(result.content) == {'error': 'requested path is a directory'}

    # Path traversing through a regular file as if it were a directory
    result = client.simulate_get(
        f'/datasets/{ds_id}/files/dataset_description.json:not_a_child',
        file_wrapper=FileWrapper,
    )
    assert result.status == falcon.HTTP_NOT_FOUND


def test_add_file(client, datalad_store):
    ds_id = 'ds000001'
    file_data = 'Test dataset README'
    response = client.simulate_post(f'/datasets/{ds_id}/files/README', body=file_data)
    assert response.status == falcon.HTTP_OK
    # Commit draft
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    assert response.status == falcon.HTTP_OK
    # Load the dataset to check for this file
    ds_obj = Dataset(os.path.join(datalad_store.annex_path, ds_id))
    test_files = ds_obj.get('README')
    assert test_files
    assert len(test_files) == 1
    with open(test_files.pop()['path']) as f:
        assert f.read() == file_data


def test_add_existing_file(client):
    ds_id = 'ds000001'
    file_data = 'should update'
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/dataset_description.json', body=file_data
    )
    assert response.status == falcon.HTTP_OK


def test_add_directory_path(client):
    ds_id = 'ds000001'
    file_data = 'complex path test'
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/sub-01:fake-image.nii', body=file_data
    )
    assert response.status == falcon.HTTP_OK


def test_update_file(client, datalad_store):
    ds_id = 'ds000001'
    file_data = 'Test dataset LICENSE'
    # First post a file
    response = client.simulate_post(f'/datasets/{ds_id}/files/LICENSE', body=file_data)
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    assert response.status == falcon.HTTP_OK
    # Then update it
    file_data = 'New test LICENSE'
    response = client.simulate_post(f'/datasets/{ds_id}/files/LICENSE', body=file_data)
    assert response.status == falcon.HTTP_OK
    # Load the dataset to check for the updated file
    ds_obj = Dataset(os.path.join(datalad_store.annex_path, ds_id))
    test_files = ds_obj.get('LICENSE')
    assert test_files
    assert len(test_files) == 1
    with open(test_files.pop()['path']) as f:
        assert f.read() == file_data


def test_file_indexing(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    # First post a couple test files
    response = client.simulate_post(f'/datasets/{ds_id}/files/LICENSE', body='GPL V3.0')
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/sub-01:anat:sub-01_T1w.nii.gz',
        body='fMRI data goes here',
    )
    assert response.status == falcon.HTTP_OK
    # Commit draft
    response = client.simulate_post(f'/datasets/{ds_id}/draft')
    assert response.status == falcon.HTTP_OK
    # Get the files in the committed tree
    root_response = client.simulate_post(
        f'/datasets/{ds_id}/tree',
        json={'trees': ['HEAD']},
    )
    assert root_response.status == falcon.HTTP_OK
    root_content = json.loads(root_response.content)
    root_files = root_content['trees']['HEAD']
    for f in [
        {
            'filename': 'dataset_description.json',
            'size': 101,
            'id': '838d19644b3296cf32637bbdf9ae5c87db34842f',
            'urls': [],
            'annexed': False,
            'symlink': False,
            'directory': False,
        },
        {
            'filename': 'LICENSE',
            'size': 8,
            'id': 'MD5E-s8--4d87586dfb83dc4a5d15c6cfa6f61e27',
            'urls': [],
            'annexed': True,
            'symlink': False,
            'directory': False,
        },
        {
            'id': '2f8451ae1016f936999aaacc0b3d79fb284ac3ea',
            'filename': 'sub-01',
            'directory': True,
            'annexed': False,
            'symlink': False,
            'size': 0,
            'urls': [],
        },
    ]:
        assert f in root_files
    # Test sub-01 directory
    sub_01_id = next(
        (f['id'] for f in root_files if f['filename'] == 'sub-01'),
        None,
    )
    sub_response = client.simulate_post(
        f'/datasets/{ds_id}/tree',
        json={'trees': [sub_01_id]},
    )
    assert sub_response.status == falcon.HTTP_OK
    sub_content = json.loads(sub_response.content)
    sub_files = sub_content['trees'][sub_01_id]
    # Test sub-01/anat directory
    anat_id = next(
        (f['id'] for f in sub_files if f['filename'] == 'anat'),
        None,
    )
    anat_response = client.simulate_post(
        f'/datasets/{ds_id}/tree',
        json={'trees': [anat_id]},
    )
    assert anat_response.status == falcon.HTTP_OK
    anat_content = json.loads(anat_response.content)
    anat_files = anat_content['trees'][anat_id]
    # Test sub-01/anat/sub-01_T1w.nii.gz file
    assert {
        'filename': 'sub-01_T1w.nii.gz',
        'size': 19,
        'id': 'MD5E-s19--8149926e49b677a5ccecf1ad565acccf.nii.gz',
        'urls': [],
        'annexed': True,
        'symlink': False,
        'directory': False,
    } in anat_files


def test_empty_file(client, new_dataset):
    """Catch any regressions for 0 length files."""
    ds_id = os.path.basename(new_dataset.path)
    # Post an empty file
    response = client.simulate_post(f'/datasets/{ds_id}/files/LICENSE', body='')
    assert response.status == falcon.HTTP_OK
    # Commit files
    response = client.simulate_post(
        f'/datasets/{ds_id}/draft', params={'validate': 'false'}
    )
    assert response.status == falcon.HTTP_OK
    # Get the files in the committed tree
    response = client.simulate_post(
        f'/datasets/{ds_id}/tree',
        json={'trees': ['HEAD']},
    )
    assert response.status == falcon.HTTP_OK
    response_content = json.loads(response.content)
    tree_files = response_content['trees']['HEAD']
    # Check that all elements exist in both lists
    print(response_content)
    assert {
        'filename': 'LICENSE',
        'size': 0,
        'id': 'MD5E-s0--d41d8cd98f00b204e9800998ecf8427e',
        'urls': [],
        'annexed': True,
        'symlink': False,
        'directory': False,
    } in tree_files
    assert {
        'filename': 'dataset_description.json',
        'size': 101,
        'id': '838d19644b3296cf32637bbdf9ae5c87db34842f',
        'urls': [],
        'annexed': False,
        'symlink': False,
        'directory': False,
    } in tree_files


def test_duplicate_file_id(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    file_body = '{}'
    # Post the same file in two paths
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/derivatives:one.json', body=file_body
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/derivatives:two.json', body=file_body
    )
    assert response.status == falcon.HTTP_OK
    # Commit files
    response = client.simulate_post(
        f'/datasets/{ds_id}/draft', params={'validate': 'false'}
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(
        f'/datasets/{ds_id}/tree',
        json={'trees': ['HEAD']},
    )
    assert response.status == falcon.HTTP_OK
    response_content = json.loads(response.content)
    root_files = response_content['trees']['HEAD']
    derivatives_tree = next(
        (f['id'] for f in root_files if f['filename'] == 'derivatives'),
        None,
    )
    response = client.simulate_post(
        f'/datasets/{ds_id}/tree',
        json={'trees': [derivatives_tree]},
    )
    assert response.status == falcon.HTTP_OK
    response_content = json.loads(response.content)
    deriv_files = response_content['trees'][derivatives_tree]
    # Find each file in the results
    file_one = next((f for f in deriv_files if f['filename'] == 'one.json'), None)
    file_two = next((f for f in deriv_files if f['filename'] == 'two.json'), None)
    # With id as the raw object hash, identical content produces identical ids
    assert file_one['id'] == file_two['id']


def test_delete_file(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    response = client.simulate_delete(
        '/datasets/{}/files'.format(ds_id),
        body='{ "filenames": ["dataset_description.json", "CHANGES"] }',
    )
    assert response.status == falcon.HTTP_OK
    assert json.loads(response.content)['deleted'] == [
        'dataset_description.json',
        'CHANGES',
    ]


def test_delete_nested_file(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/derivatives:LICENSE', body='GPL V3.0'
    )
    assert response.status == falcon.HTTP_OK
    # Commit new nested file
    response = client.simulate_post(
        f'/datasets/{ds_id}/draft', params={'validate': 'false'}
    )
    assert response.status == falcon.HTTP_OK
    # Delete new nested file + an existing file
    response = client.simulate_delete(
        '/datasets/{}/files'.format(ds_id),
        body='{ "filenames": ["derivatives:LICENSE", "CHANGES"] }',
    )
    assert response.status == falcon.HTTP_OK
    assert json.loads(response.content)['deleted'] == ['derivatives/LICENSE', 'CHANGES']


def test_delete_file_removes_from_working_tree(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    response = client.simulate_delete(
        f'/datasets/{ds_id}/files', body='{ "filenames": ["CHANGES"] }'
    )
    assert response.status == falcon.HTTP_OK
    # Removed from the working tree and the index, not just the commit
    assert not os.path.exists(os.path.join(new_dataset.path, 'CHANGES'))
    repo = pygit2.Repository(new_dataset.path)
    index_paths = [entry.path for entry in repo.index]
    assert 'CHANGES' not in index_paths
    # Untouched files are still present in both
    assert os.path.exists(os.path.join(new_dataset.path, 'dataset_description.json'))
    assert 'dataset_description.json' in index_paths


def test_delete_directory(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    for filename in ('derivatives:LICENSE', 'derivatives:sub-01:stats.tsv'):
        response = client.simulate_post(
            f'/datasets/{ds_id}/files/{filename}', body='test content'
        )
        assert response.status == falcon.HTTP_OK
    response = client.simulate_post(
        f'/datasets/{ds_id}/draft', params={'validate': 'false'}
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_delete(
        f'/datasets/{ds_id}/files', body='{ "filenames": ["derivatives"] }'
    )
    assert response.status == falcon.HTTP_OK
    assert json.loads(response.content)['deleted'] == ['derivatives']
    assert not os.path.exists(os.path.join(new_dataset.path, 'derivatives'))
    repo = pygit2.Repository(new_dataset.path)
    assert not [
        entry.path for entry in repo.index if entry.path.startswith('derivatives/')
    ]


def test_delete_prunes_emptied_directories(client, new_dataset):
    """Deleting the last file in a directory should not leave the directory behind."""
    ds_id = os.path.basename(new_dataset.path)
    response = client.simulate_post(
        f'/datasets/{ds_id}/files/sub-01:anat:sub-01_T1w.json', body='{}'
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_post(
        f'/datasets/{ds_id}/draft', params={'validate': 'false'}
    )
    assert response.status == falcon.HTTP_OK
    response = client.simulate_delete(
        f'/datasets/{ds_id}/files',
        body='{ "filenames": ["sub-01:anat:sub-01_T1w.json"] }',
    )
    assert response.status == falcon.HTTP_OK
    assert not os.path.exists(os.path.join(new_dataset.path, 'sub-01'))


def test_delete_leaves_untracked_files_alone(client, new_dataset):
    """Only the requested paths are removed, unrelated untracked files survive."""
    ds_id = os.path.basename(new_dataset.path)
    untracked = os.path.join(new_dataset.path, 'untracked.txt')
    with open(untracked, 'w') as f:
        f.write('not committed')
    response = client.simulate_delete(
        f'/datasets/{ds_id}/files', body='{ "filenames": ["CHANGES"] }'
    )
    assert response.status == falcon.HTTP_OK
    assert os.path.exists(untracked)


def test_delete_does_not_rewrite_unrequested_paths(client, new_dataset):
    """A delete only touches the paths it was asked to delete.

    A full checkout of the index would also restore any other tracked file missing from
    the working tree, so an unrelated delete could rewrite arbitrary amounts of a large
    dataset as a side effect.
    """
    ds_id = os.path.basename(new_dataset.path)
    missing = os.path.join(new_dataset.path, 'dataset_description.json')
    os.remove(missing)
    response = client.simulate_delete(
        f'/datasets/{ds_id}/files', body='{ "filenames": ["CHANGES"] }'
    )
    assert response.status == falcon.HTTP_OK
    assert not os.path.exists(os.path.join(new_dataset.path, 'CHANGES'))
    assert not os.path.exists(missing)


def test_target_path_rejects_paths_outside_dataset(tmp_path):
    dataset_root = str(tmp_path)
    with pytest.raises(ValueError):
        target_path(dataset_root, '../outside.txt')
    with pytest.raises(ValueError):
        target_path(dataset_root, 'sub-01/../../outside.txt')
    with pytest.raises(ValueError):
        target_path(dataset_root, '/etc/passwd')
    with pytest.raises(ValueError):
        target_path(dataset_root, '.')
    with pytest.raises(ValueError):
        target_path(dataset_root, '.git/config')
    assert target_path(dataset_root, 'sub-01/anat/sub-01_T1w.nii.gz') == os.path.join(
        dataset_root, 'sub-01/anat/sub-01_T1w.nii.gz'
    )


def test_delete_non_existing_file(client, new_dataset):
    ds_id = os.path.basename(new_dataset.path)
    response = client.simulate_delete(
        f'/datasets/{ds_id}/files', body='{ "filenames": ["fake", "test"]}'
    )
    assert response.status == falcon.HTTP_OK
    assert (
        json.loads(response.content)['error']
        == 'the following files not found: fake, test'
    )


def test_parse_s3_annex_url():
    # 'ex' is an impossible bucket name for an example
    parsed = parse_s3_annex_url(
        'https://s3.amazonaws.com/ex/ds001077/sub-02/anat/sub-02_T1w.nii.gz?versionId=tMYX62XJtDqDw_0nfS0CUtRx4rrXn_OD',
        'ex',
    )
    assert parsed['VersionId'] == 'tMYX62XJtDqDw_0nfS0CUtRx4rrXn_OD'
    assert parsed['Key'] == 'ds001077/sub-02/anat/sub-02_T1w.nii.gz'
