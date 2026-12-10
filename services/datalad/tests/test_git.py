import gzip
import asyncio
import os
import subprocess
import zlib
from unittest.mock import AsyncMock, MagicMock, patch

import falcon
from falcon import testing
import jwt
import pygit2
import pytest

from datalad.api import Dataset

from datalad_service.common import events, git
from datalad_service.common.asyncio import run_check
from datalad_service.common.git import (
    OpenNeuroGitError,
    _normalize_line_endings_in_file,
    git_commit,
)
from datalad_service.handlers.git import _parse_commit, _stream_request_to_stdin


gzip_compress = zlib.compressobj(9, zlib.DEFLATED, zlib.MAX_WBITS | 16)


test_auth = 'Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJmZDQ0ZjVjNS1iMjFiLTQyMGItOTU1NS1hZjg1NmVmYzk0NTIiLCJlbWFpbCI6Im5lbGxAc3F1aXNoeW1lZGlhLmNvbSIsInByb3ZpZGVyIjoiZ29vZ2xlIiwibmFtZSI6Ik5lbGwgSGFyZGNhc3RsZSIsImFkbWluIjp0cnVlLCJzY29wZXMiOlsiZGF0YXNldDpnaXQ6d3JpdGUiLCJkYXRhc2V0OmdpdDpyZWFkIl0sImRhdGFzZXQiOiJkczAwMDAwMSIsImlhdCI6MTYwODQxMDYxMiwiZXhwIjoyMTQ3NDgzNjQ3fQ.UctrTJ7OKNRpEMftzhFIMmTkjYDDYl1zrSsNxhtNeO0'


def test_git_show(new_dataset):
    repo = pygit2.Repository(new_dataset.path)
    assert (
        git.git_show(repo, 'HEAD', 'dataset_description.json')
        == '{"BIDSVersion": "1.0.2", "License": "This is not a real dataset", "Name": "Test fixture new dataset"}'
    )


non_utf8_events = b"""onset	duration	trial_type	stim_file
6	90	Scramble Fix B\xff\xfd\xff\xfd	cond2_run-02.mp4
105	90	Intact A	cond2_run-02.mp4
204	90	Scramble Rnd C V3	cond2_run-02.mp4
303	90	Intact A	cond2_run-02.mp4
402	90	Scramble Fix B	cond2_run-02.mp4
501	90	Scramble Rnd C V4	cond2_run-02.mp4"""


def test_git_show_non_iso_test(new_dataset):
    ds = Dataset(new_dataset.path)
    events_path = os.path.join(ds.path, 'events.tsv')
    with open(events_path, 'wb') as f:
        f.write(non_utf8_events)
    ds.save(events_path)
    ds.close()
    repo = pygit2.Repository(new_dataset.path)
    assert git.git_show(repo, 'HEAD', 'events.tsv') == non_utf8_events.decode('cp775')


dataset_description_4096 = """{
    "Name": "Auditory Tones",
    "BIDSVersion": "1.8.0",
    "DatasetType": "raw",
    "Authors": [
        "Lonike K Faes",
        "Agustin Lage-Castellanos",
        "Giancarlo Valente",
        "Zidan Yu",
        "Martijn A. Cloos",
        "Luca Vizioli",
        "Steen Moeller",
        "Essa Yacoub",
        "Federico De Martino"
    ],
    "Funding": [
        "National Institute of Health grant (RF1MH116978-01)",
        "National Institute of Health grant (P41EB027061)",
        "European Research Council (ERC) under the European Union’s Horizon 2020 research and innovation programme (grant agreement No. 101001270)"
    ]
}""".encode()


def test_git_show_unicode_after_4096(new_dataset):
    ds = Dataset(new_dataset.path)
    desc_path = os.path.join(ds.path, 'dataset_description.json')
    with open(desc_path, 'wb') as f:
        f.write(dataset_description_4096)
    ds.save(desc_path)
    ds.close()
    repo = pygit2.Repository(new_dataset.path)
    assert git.git_show(
        repo, 'HEAD', 'dataset_description.json'
    ) == dataset_description_4096.decode('utf-8')


def test_git_tag(new_dataset):
    repo = pygit2.Repository(new_dataset.path)
    assert git.git_tag(repo) == []
    # Create a tag and check again
    repo.references.create('refs/tags/test-tag', str(repo.head.target))
    assert git.git_tag(repo)[0].name == 'refs/tags/test-tag'


def test_git_refs_resource(client):
    ds_id = 'ds000001'
    response = client.simulate_get(
        f'/git/0/{ds_id}/info/refs?service=git-receive-pack',
        headers={'authorization': test_auth},
    )
    assert response.status == falcon.HTTP_OK
    # A basic check for the terminator sequence at the end
    assert b'0000' == response.content[-4:]
    lines = response.content.decode().split('\n')
    # We expect preamble, three objects, and a 0000 terminator
    assert len(lines) == 6
    assert 'service=git-receive-pack' in lines[0]
    # Check master ref looks right
    assert lines[3][0:4] == '003d'
    assert lines[3][4:44].isalnum()  # 40 character sha256
    assert lines[3][44] == ' '  # delimiter
    assert lines[3][45:] == 'refs/heads/main'


def test_git_upload_resource(client):
    ds_id = 'ds000001'
    get_response = client.simulate_get(
        f'/git/0/{ds_id}/info/refs?service=git-upload-pack',
        headers={'authorization': test_auth},
    )
    lines = get_response.content.decode().split('\n')
    # Grab two refs to ask for
    annex = lines[2][4:44]
    head = lines[3][4:44]
    upload_pack_input = '0032want {}\n0032want {}\n00000009done\n'.format(head, annex)
    # Ask for them
    response = client.simulate_post(
        f'/git/0/{ds_id}/git-upload-pack',
        headers={'authorization': test_auth},
        body=upload_pack_input,
    )
    assert response.status == falcon.HTTP_OK
    # Just look for the start of a pack stream
    assert response.content[0:12] == b'0008NAK\nPACK'


def test_git_upload_resource_gzip(client):
    ds_id = 'ds000001'
    get_response = client.simulate_get(
        f'/git/0/{ds_id}/info/refs?service=git-upload-pack',
        headers={'authorization': test_auth},
    )
    lines = get_response.content.decode().split('\n')
    # Grab two refs to ask for
    annex = lines[2][4:44]
    head = lines[3][4:44]
    upload_pack_input = '0032want {}\n0032want {}\n00000009done\n'.format(head, annex)
    gzipped_input = (
        gzip_compress.compress(upload_pack_input.encode()) + gzip_compress.flush()
    )
    # Ask for them
    response = client.simulate_post(
        f'/git/0/{ds_id}/git-upload-pack',
        headers={'authorization': test_auth, 'content-encoding': 'gzip'},
        body=gzipped_input,
    )
    assert response.status == falcon.HTTP_OK
    # Just look for the start of a pack stream
    assert response.content[0:12] == b'0008NAK\nPACK'


def test_git_receive_resource(client):
    ds_id = 'ds000001'
    get_response = client.simulate_get(
        f'/git/0/{ds_id}/info/refs?service=git-upload-pack',
        headers={'authorization': test_auth},
    )
    lines = get_response.content.decode().split('\n')
    # Just try a noop push to avoid changing the test dataset
    receive_pack_input = '0000'
    response = client.simulate_post(
        f'/git/0/{ds_id}/git-receive-pack',
        headers={'authorization': test_auth},
        body=receive_pack_input,
    )
    assert response.status == falcon.HTTP_OK


def test_parse_commit():
    noop = b'0000'
    single = b'00787d1665144a3a975c05f1f43902ddaf084e784dbe 74730d410fcb6603ace96f1dc55ea6196122532d refs/heads/debug\x00 report-status-v20000PACK\x00\x00\x00\x02'
    multiple = b'00677d1665144a3a975c05f1f43902ddaf084e784dbe 74730d410fcb6603ace96f1dc55ea6196122532d refs/heads/debug\n006874730d410fcb6603ace96f1dc55ea6196122532d 5a3f6be755bbb7deae50065988cbfa1ffa9ab68a refs/heads/master\n0000\nextra data\n'
    multiple_with_caps_no_lf = (
        b'00787d1665144a3a975c05f1f43902ddaf084e784dbe 74730d410fcb6603ace96f1dc55ea6196122532d refs/heads/debug\x00 report-status-v2'
        b'006874730d410fcb6603ace96f1dc55ea6196122532d 5a3f6be755bbb7deae50065988cbfa1ffa9ab68a refs/heads/master\n'
        b'0000PACK\x00\x00\x00\x02'
    )
    deletion_then_update = (
        b'00677d1665144a3a975c05f1f43902ddaf084e784dbe 0000000000000000000000000000000000000000 refs/heads/debug\n'
        b'006874730d410fcb6603ace96f1dc55ea6196122532d 5a3f6be755bbb7deae50065988cbfa1ffa9ab68a refs/heads/master\n'
        b'0000\n'
    )
    assert _parse_commit(noop) == []
    assert _parse_commit(single) == [
        ('74730d410fcb6603ace96f1dc55ea6196122532d', 'refs/heads/debug')
    ]
    assert _parse_commit(multiple) == [
        ('74730d410fcb6603ace96f1dc55ea6196122532d', 'refs/heads/debug'),
        ('5a3f6be755bbb7deae50065988cbfa1ffa9ab68a', 'refs/heads/master'),
    ]
    assert _parse_commit(multiple_with_caps_no_lf) == [
        ('74730d410fcb6603ace96f1dc55ea6196122532d', 'refs/heads/debug'),
        ('5a3f6be755bbb7deae50065988cbfa1ffa9ab68a', 'refs/heads/master'),
    ]
    assert _parse_commit(deletion_then_update) == [
        ('0000000000000000000000000000000000000000', 'refs/heads/debug'),
        ('5a3f6be755bbb7deae50065988cbfa1ffa9ab68a', 'refs/heads/master'),
    ]


def _make_dataset_auth(dataset_id):
    token = jwt.encode(
        {
            'sub': 'test-user',
            'scopes': ['dataset:git:read', 'dataset:git:write'],
            'dataset': dataset_id,
        },
        'test-secret-please-ignore',
        algorithm='HS256',
    )
    return f'Bearer {token}'


def test_git_missing_dataset_returns_404(client):
    ds_id = 'ds999999'
    headers = {'authorization': _make_dataset_auth(ds_id)}

    refs_resp = client.simulate_get(
        f'/git/0/{ds_id}/info/refs?service=git-upload-pack',
        headers=headers,
    )
    assert refs_resp.status == falcon.HTTP_NOT_FOUND

    upload_resp = client.simulate_post(
        f'/git/0/{ds_id}/git-upload-pack',
        headers=headers,
        body=b'0000',
    )
    assert upload_resp.status == falcon.HTTP_NOT_FOUND

    receive_resp = client.simulate_post(
        f'/git/0/{ds_id}/git-receive-pack',
        headers=headers,
        body=b'0000',
    )
    assert receive_resp.status == falcon.HTTP_NOT_FOUND


def test_git_invalid_gzip_returns_400(client):
    ds_id = 'ds000001'
    headers = {'authorization': test_auth, 'content-encoding': 'gzip'}

    upload_resp = client.simulate_post(
        f'/git/0/{ds_id}/git-upload-pack',
        headers=headers,
        body=b'not-valid-gzip',
    )
    assert upload_resp.status == falcon.HTTP_BAD_REQUEST

    receive_resp = client.simulate_post(
        f'/git/0/{ds_id}/git-receive-pack',
        headers=headers,
        body=b'not-valid-gzip',
    )
    assert receive_resp.status == falcon.HTTP_BAD_REQUEST


def test_git_receive_noop_skips_post_push_hooks(client):
    ds_id = 'ds000001'
    with (
        patch(
            'datalad_service.handlers.git.on_head', new_callable=AsyncMock
        ) as mock_on_head,
        patch('datalad_service.handlers.git.log_git_event') as mock_log,
    ):
        response = client.simulate_post(
            f'/git/0/{ds_id}/git-receive-pack',
            headers={'authorization': test_auth},
            body=b'0000',
        )
        assert response.status == falcon.HTTP_OK
        mock_on_head.assert_not_called()
        mock_log.assert_not_called()


def test_git_receive_failed_subprocess_skips_post_push_hooks(client):
    ds_id = 'ds000001'
    payload = (
        b'00677d1665144a3a975c05f1f43902ddaf084e784dbe '
        b'74730d410fcb6603ace96f1dc55ea6196122532d refs/heads/debug\n0000\n'
    )

    mock_process = MagicMock()
    mock_process.returncode = None
    mock_process.stdin = MagicMock()
    mock_process.stdin.is_closing.return_value = False
    mock_process.stdin.drain = AsyncMock()
    mock_process.stdout = MagicMock()
    mock_process.stdout.read = AsyncMock(return_value=b'')
    mock_process.stderr = MagicMock()
    mock_process.stderr.read = AsyncMock(return_value=b'')

    async def _fail_wait():
        mock_process.returncode = 1
        return 1

    mock_process.wait = AsyncMock(side_effect=_fail_wait)

    with (
        patch(
            'datalad_service.handlers.git.asyncio.create_subprocess_exec',
            new_callable=AsyncMock,
            return_value=mock_process,
        ),
        patch(
            'datalad_service.handlers.git.on_head', new_callable=AsyncMock
        ) as mock_on_head,
        patch('datalad_service.handlers.git.log_git_event') as mock_log,
    ):
        response = client.simulate_post(
            f'/git/0/{ds_id}/git-receive-pack',
            headers={'authorization': test_auth},
            body=payload,
        )
        assert response.status == falcon.HTTP_OK
        mock_on_head.assert_not_called()
        mock_log.assert_not_called()


@pytest.mark.asyncio
@pytest.mark.parametrize('use_gzip', [False, True])
async def test_stream_request_to_stdin_split_ref_chunks(use_gzip):
    payload = (
        b'00787d1665144a3a975c05f1f43902ddaf084e784dbe '
        b'74730d410fcb6603ace96f1dc55ea6196122532d refs/heads/debug\x00 report-status-v2'
        b'006874730d410fcb6603ace96f1dc55ea6196122532d '
        b'5a3f6be755bbb7deae50065988cbfa1ffa9ab68a refs/heads/master\n'
        b'0000PACK'
    )
    wire_bytes = gzip.compress(payload) if use_gzip else payload
    chunks = [wire_bytes[i : i + 17] for i in range(0, len(wire_bytes), 17)] + [b'']

    req = MagicMock()
    req.get_header.return_value = 'gzip' if use_gzip else None
    req.stream.read = AsyncMock(side_effect=chunks)

    written = bytearray()
    process = MagicMock()
    process.stdin.write = lambda data: written.extend(data)
    process.stdin.drain = AsyncMock()
    process.stdin.is_closing.return_value = False

    refs = await _stream_request_to_stdin(req, process, parse_refs=True)
    assert bytes(written) == payload
    assert refs == [
        ('74730d410fcb6603ace96f1dc55ea6196122532d', 'refs/heads/debug'),
        ('5a3f6be755bbb7deae50065988cbfa1ffa9ab68a', 'refs/heads/master'),
    ]
    assert process.stdin.drain.await_count >= 2
    process.stdin.close.assert_called_once()


def test_log_git_event_sets_timeout(monkeypatch):
    captured = {}

    class FakeResponse:
        def raise_for_status(self):
            pass

    def fake_post(*args, **kwargs):
        captured.update(kwargs)
        return FakeResponse()

    monkeypatch.setattr(events.requests, 'post', fake_post)
    events.log_git_event('ds000001', 'abc123', 'refs/heads/main', 'tok')
    assert captured['timeout'] == events.GIT_EVENT_TIMEOUT_SECONDS


def test_git_tag_tree(new_dataset):
    tag = '1.0.0'
    repo = pygit2.Repository(new_dataset.path)
    # Create a tag
    repo.references.create(f'refs/tags/{tag}', str(repo.head.target))
    assert git.git_tag_tree(repo, tag) == repo.get(repo.head.target).tree_id


def test_git_tree(new_dataset):
    repo = pygit2.Repository(new_dataset.path)
    tree = git.git_tree(repo, str(repo.head.target), 'dataset_description.json')
    assert tree.id == repo.get(repo.head.target).tree_id


@pytest.mark.asyncio
async def test_git_show_directory_raises(new_dataset):
    ds = Dataset(new_dataset.path)
    sub_dir = os.path.join(ds.path, 'sub-01')
    os.makedirs(sub_dir, exist_ok=True)
    file_path = os.path.join(sub_dir, 'scans.tsv')
    with open(file_path, 'w') as f:
        f.write('filename\n')
    ds.save(file_path)
    ds.close()

    repo = pygit2.Repository(new_dataset.path)
    with pytest.raises(IsADirectoryError):
        await git.git_show_content(repo, 'HEAD', 'sub-01')
    with pytest.raises(IsADirectoryError):
        git.git_show(repo, 'HEAD', 'sub-01')
    tree_id = str(repo.get(repo.head.target).tree['sub-01'].id)
    with pytest.raises(KeyError):
        git.git_show_object(repo, tree_id)


@pytest.mark.parametrize(
    'chunk_size,content,expected',
    [
        # \r\n fully within a chunk
        (64, b'hello\r\nworld\r\n', b'hello\nworld\n'),
        # \r\n split across chunk boundary: \r at end of first chunk, \n at start of second
        (6, b'hello\r\nworld\r\n', b'hello\nworld\n'),
        # Multiple boundary splits with a 5-byte chunk: "ab\r\n" + "cd\r\n"
        (3, b'ab\r\ncd\r\n', b'ab\ncd\n'),
        # No CRLF at all — file should be unchanged
        (4, b'hello\nworld\n', b'hello\nworld\n'),
        # Lone \r not followed by \n should be preserved
        (4, b'hello\rworld\r\n', b'hello\rworld\n'),
    ],
    ids=[
        'crlf-within-chunk',
        'crlf-split-across-boundary',
        'multiple-boundary-splits',
        'no-crlf-unchanged',
        'lone-cr-preserved',
    ],
)
@pytest.mark.asyncio
async def test_normalize_line_endings_boundary(tmp_path, chunk_size, content, expected):
    """Test CRLF normalization including the case where \\r\\n is split across chunk boundaries."""
    test_file = tmp_path / 'test.tsv'
    test_file.write_bytes(content)

    with patch('datalad_service.common.git.CHUNK_SIZE_BYTES', chunk_size):
        await _normalize_line_endings_in_file(str(test_file), str(tmp_path))

    assert test_file.read_bytes() == expected


@pytest.mark.asyncio
async def test_git_commit_runs_annex_add_nonblocking(new_dataset):
    repo = pygit2.Repository(new_dataset.path)
    in_flight = asyncio.Event()
    proceed = asyncio.Event()
    recorded_calls = []

    async def fake_run_check(command, cwd):
        recorded_calls.append((command, cwd))
        in_flight.set()
        await proceed.wait()
        return ''

    async def concurrent_heartbeat():
        await in_flight.wait()
        proceed.set()
        return 'ok'

    with patch('datalad_service.common.git.run_check', side_effect=fake_run_check):
        heartbeat_task = asyncio.create_task(concurrent_heartbeat())
        await git_commit(repo, ['-leading-dash.txt'])
        assert await heartbeat_task == 'ok'

        in_flight.clear()
        proceed.clear()
        heartbeat_task = asyncio.create_task(concurrent_heartbeat())
        await git_commit(repo, [])
        assert await heartbeat_task == 'ok'

    assert recorded_calls[0] == (
        ['git-annex', 'add', '--', '-leading-dash.txt'],
        repo.workdir,
    )
    assert recorded_calls[1] == (['git-annex', 'add'], repo.workdir)


@pytest.mark.asyncio
async def test_git_commit_raises_on_annex_add_failure(new_dataset):
    repo = pygit2.Repository(new_dataset.path)
    err = subprocess.CalledProcessError(
        1, ['git-annex', 'add', '--', '.'], output=b'out', stderr=b'boom'
    )
    with patch(
        'datalad_service.common.git.run_check',
        new_callable=AsyncMock,
        side_effect=err,
    ):
        with pytest.raises(OpenNeuroGitError, match='git-annex add failed'):
            await git_commit(repo, ['.'])


@pytest.mark.asyncio
async def test_run_check_terminates_process_on_cancel(tmp_path):
    started = asyncio.Event()
    mock_process = MagicMock()
    mock_process.returncode = None

    async def hanging_communicate():
        started.set()
        await asyncio.Event().wait()

    async def finish_wait():
        mock_process.returncode = -15
        return -15

    mock_process.communicate = AsyncMock(side_effect=hanging_communicate)
    mock_process.wait = AsyncMock(side_effect=finish_wait)

    with patch(
        'datalad_service.common.asyncio.asyncio.create_subprocess_exec',
        new_callable=AsyncMock,
        return_value=mock_process,
    ):
        task = asyncio.create_task(run_check(['sleep', '10'], str(tmp_path)))
        await started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

    mock_process.terminate.assert_called_once()
    mock_process.wait.assert_awaited_once()
