import asyncio
import logging
import os
import pathlib
import re
import subprocess

import aiofiles
import httpx
import pygit2
import sentry_sdk
from charset_normalizer import from_bytes

from datalad_service.common.annex import annex_key_re, test_key_remote
from datalad_service.common.asyncio import run_check
from datalad_service.common.const import CHUNK_SIZE_BYTES
from datalad_service.common.onchange import on_head

tag_ref = re.compile('^refs/tags/')

COMMITTER_NAME = 'Git Worker'
COMMITTER_EMAIL = 'git@openneuro.org'

logger = logging.getLogger(__name__)


class OpenNeuroGitError(Exception):
    """OpenNeuro git repo states that should not arise under normal use but may be a valid git operation in other contexts."""


def git_show(repo, committish, obj):
    """Equivalent to `git show <committish>:<obj>` on `repo` repository."""
    commit, _ = repo.resolve_refish(committish)
    git_obj = commit.tree / obj
    if isinstance(git_obj, pygit2.Tree):
        raise IsADirectoryError(f'"{obj}" is a directory, not a file')
    if not isinstance(git_obj, pygit2.Blob):
        raise KeyError(f'"{obj}" is not a blob in git tree')
    with pygit2.BlobIO(git_obj) as f:
        data_bytes = f.read()
    result = from_bytes(data_bytes).best()
    return str(result)


async def optional_await(maybe_awaitable, *args, **kwargs):
    """Await a non-couroutine function."""
    if asyncio.iscoroutinefunction(maybe_awaitable):
        return await maybe_awaitable(*args, **kwargs)
    else:
        return maybe_awaitable(*args, **kwargs)


async def stream_from_reader(reader, start=None, chunk_size: int = 1024):
    """Stream from an asyncio or pygit2.BlobIO reader."""
    if start is not None:
        yield start
    try:
        while True:
            chunk = await optional_await(reader.read, chunk_size)
            if not chunk:
                break
            yield chunk
    finally:
        await optional_await(reader.close)


async def stream_from_url(url, chunk_size: int = CHUNK_SIZE_BYTES):
    """Stream from an HTTP URL using httpx."""
    async with (
        httpx.AsyncClient() as client,
        client.stream('GET', url) as response,
    ):
        if response.status_code == 404:
            raise FileNotFoundError(f'Remote object not found at {url}')
        response.raise_for_status()
        async for chunk in response.aiter_bytes(chunk_size=chunk_size):
            yield chunk


async def git_show_content(repo, committish, filename, stream_remote: bool = False):
    """
    Similar to git_show but resolves annexed content if possible.

    Returns a stream for the consumer.
    Annex content is typically much larger and worth streaming.
    """
    dataset_root = str(pathlib.Path(repo.path).parent)
    commit, _ = repo.resolve_refish(committish)
    blob = commit.tree / filename
    if isinstance(blob, pygit2.Tree):
        raise IsADirectoryError(f'"{filename}" is a directory, not a file')
    if not isinstance(blob, pygit2.Blob):
        raise KeyError(f'"{filename}" is not a blob in git tree')
    blobio = pygit2.BlobIO(blob)
    initial_bytes = blobio.read(4096)
    if initial_bytes.find(b'.git/annex') != -1:
        with blobio:
            result = str(from_bytes(initial_bytes + blobio.read()).best())
        # Resolve absolute path for annex target
        target_path = os.path.normpath(
            os.path.join(dataset_root, os.path.dirname(filename), result)
        )
        # Verify the annex path is within the dataset dir
        if dataset_root == os.path.commonpath((dataset_root, target_path)):
            if os.path.exists(target_path):
                file_obj = await aiofiles.open(target_path, 'rb')
                return stream_from_reader(file_obj), os.path.getsize(target_path)
            elif not stream_remote:
                raise FileNotFoundError(f'{target_path} is not present locally')
            else:
                key = os.path.basename(target_path)
                remote_url = test_key_remote(repo, key)
                if not remote_url:
                    raise FileNotFoundError(
                        f'{target_path} not found locally or in remote'
                    )
                match = annex_key_re.match(key)
                size = int(match.group('size')) if match else None
                if size is None:
                    async with httpx.AsyncClient() as client:
                        head_resp = await client.head(remote_url)
                        if 'content-length' in head_resp.headers:
                            size = int(head_resp.headers['content-length'])
                return stream_from_url(remote_url), size
        else:
            raise OpenNeuroGitError('Invalid symlinked path in git_show_content')
    else:
        # Git object
        return stream_from_reader(blobio, start=initial_bytes), blob.size


def git_show_object(repo, obj):
    git_obj = repo.get(obj)
    if git_obj:
        if not isinstance(git_obj, pygit2.Blob):
            raise KeyError('object is not a blob')
        # Use the BlobIO reader to get filtered content
        with pygit2.BlobIO(git_obj) as f:
            return f.read().decode()
    else:
        raise KeyError('object not found in repository')


def git_tree(repo, committish, filepath):
    """Retrieve the tree parent for a given commit and filename."""
    path = pathlib.Path(filepath)
    commit, _ = repo.resolve_refish(committish)
    tree = commit.tree
    for part in path.parts[:-1]:
        tree = tree / part
        if not isinstance(tree, pygit2.Tree):
            raise KeyError(f'"{part}" is not a tree in "{filepath}"')
    return tree


def delete_tag(path, tag):
    repo = pygit2.Repository(path)
    repo.references.delete(f'refs/tags/{tag}')


def git_tag(repo):
    return [repo.references[r] for r in repo.references if tag_ref.match(r)]


def git_tag_tree(repo, tag):
    """Return the tree object id for a local tag."""
    tag_reference = repo.references[f'refs/tags/{tag}']
    return repo.get(tag_reference.target).tree_id


def git_rename_master_to_main(repo):
    # Make sure the main branch is used, update if needed
    master_branch = repo.branches.get('master')
    # Only rename master, don't update other branches if set to HEAD
    if master_branch and repo.references['HEAD'].target == 'refs/heads/master':
        main_branch = master_branch.rename('main', True)
        # Abort the commit if this didn't work
        if not main_branch.is_head():
            raise Exception('Unable to rename master branch to main')
        repo.references['HEAD'].set_target('refs/heads/main')


async def _normalize_line_endings_in_file(full_path, repo_temp_path):
    """
    Given a file path, normalize line endings from CRLF to LF.
    """
    changed = False
    async with aiofiles.tempfile.NamedTemporaryFile(
        'wb', dir=repo_temp_path, delete=False
    ) as tmp:
        temp_path = tmp.name
        try:
            async with aiofiles.open(full_path, 'rb') as f:
                carry = b''
                while chunk := await f.read(CHUNK_SIZE_BYTES):
                    chunk = carry + chunk
                    # Hold back a trailing \r — it might be half of \r\n
                    if chunk.endswith(b'\r'):
                        carry = b'\r'
                        chunk = chunk[:-1]
                    else:
                        carry = b''
                    normalized = chunk.replace(b'\r\n', b'\n')
                    if not changed and len(normalized) != len(chunk):
                        changed = True
                    await tmp.write(normalized)
                # Flush any held-back \r (lone \r at EOF)
                if carry:
                    await tmp.write(carry)
            if changed:
                os.rename(temp_path, full_path)
            else:
                os.unlink(temp_path)
        except:
            os.unlink(temp_path)
            raise


async def git_commit(
    repo, file_paths, author=None, message='[OpenNeuro] Recorded changes', parents=None
):
    """Commit array of paths at HEAD."""
    # master -> main if required
    git_rename_master_to_main(repo)
    # Early abort for this commit if HEAD is not main
    if repo.references['HEAD'].target != 'refs/heads/main':
        raise OpenNeuroGitError(
            'HEAD points at invalid branch name ({}) and commit was aborted'.format(
                repo.references['HEAD'].target
            )
        )

    # Get the list of modified files to check for line endings
    modified_files = {
        path
        for path, flags in repo.status().items()
        if flags != pygit2.GIT_STATUS_CURRENT
    }
    # Temporary path for line ending normalization
    repo_temp_path = repo.path + '/openneuro/tmp'
    os.makedirs(repo_temp_path, exist_ok=True)
    # Normalize line endings for any files with the eol attribute
    for file_path in modified_files:
        try:
            eol_attr = repo.get_attr(file_path, 'eol')
            if eol_attr == 'lf':
                full_path = os.path.join(repo.workdir, file_path)
                await _normalize_line_endings_in_file(full_path, repo_temp_path)
        except (KeyError, ValueError, IOError) as e:
            logger.warning(f"Could not process line endings for '{file_path}': {e}")

    # Refresh index with git-annex specific handling
    annex_command = (
        ['git-annex', 'add', '--', *file_paths] if file_paths else ['git-annex', 'add']
    )
    try:
        await run_check(annex_command, repo.workdir)
    except subprocess.CalledProcessError as e:
        sentry_sdk.capture_exception(e)
        logger.error(f'Error running git-annex add for paths {file_paths}: {e}')
        logger.error(f'Stderr: {e.stderr}')
        logger.error(f'Stdout: {e.stdout}')
        raise OpenNeuroGitError(f'git-annex add failed: {e.stderr}') from e
    # git-annex add updates the index, make sure we reload it
    try:
        repo.index.read(force=True)
        logger.debug('Reloaded index after git-annex add.')
    except Exception as e:
        sentry_sdk.capture_exception(e)
        logger.error(f'Failed to read index after git-annex add: {e}')
        raise OpenNeuroGitError(f'Failed to read index: {e}') from e
    return await git_commit_index(repo, author, message, parents)


async def git_commit_index(
    repo, author=None, message='[OpenNeuro] Recorded changes', parents=None
):
    """Commit any existing index changes."""
    committer = pygit2.Signature(COMMITTER_NAME, COMMITTER_EMAIL)
    if not author:
        author = committer

    parent_commits = [repo.head.target] if parents is None else parents
    if len(parent_commits) == 1 and not any(
        repo.index.diff_to_tree(repo.get(parent_commits[0]).tree)
    ):
        # No changes to commit
        return

    tree = repo.index.write_tree()
    commit = repo.create_commit(
        'refs/heads/main', author, committer, message, tree, parent_commits
    )
    repo.head.set_target(commit)
    await on_head(repo.workdir)
    return commit
