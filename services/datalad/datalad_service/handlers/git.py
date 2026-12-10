import asyncio
import logging
import os
import zlib

import falcon
import sentry_sdk

from datalad_service.common.events import log_git_event
from datalad_service.common.const import CHUNK_SIZE_BYTES
from datalad_service.common.onchange import on_head


cache_control = ['no-cache', 'max-age=0', 'must-revalidate']
expires = 'Fri, 01 Jan 1980 00:00:00 GMT'

MAX_REF_HEADER_BYTES = 1024 * 1024
MAX_STDERR_BYTES = 64 * 1024


def _parse_commit(chunk):
    """Read the commit and reference being updated from git-receive-pack."""
    references = []
    pos = 0
    chunk_len = len(chunk)
    while pos + 4 <= chunk_len:
        try:
            pkt_len = int(chunk[pos : pos + 4], 16)
        except ValueError:
            break
        if pkt_len == 0:
            break
        if pkt_len < 4:
            pos += 4
            continue
        if pos + pkt_len > chunk_len:
            break
        payload = chunk[pos + 4 : pos + pkt_len]
        pos += pkt_len
        data = payload.split(b'\x00', 1)[0].rstrip(b'\r\n')
        parts = data.split(b' ')
        if len(parts) != 3:
            continue
        _, target, reference = parts
        references.append((target.decode(), reference.decode()))
    return references


def _has_ref_flush(buf):
    """Return True once the pkt-line ref-update header flush packet is present."""
    pos = 0
    buf_len = len(buf)
    while pos + 4 <= buf_len:
        try:
            pkt_len = int(buf[pos : pos + 4], 16)
        except ValueError:
            return True
        if pkt_len == 0:
            return True
        if pkt_len < 4:
            pos += 4
        elif pos + pkt_len > buf_len:
            return False
        else:
            pos += pkt_len
    return False


async def _drain_stderr(stderr):
    """Read stderr concurrently to prevent pipe deadlocks while bounding memory."""
    buf = bytearray()
    while True:
        chunk = await stderr.read(CHUNK_SIZE_BYTES)
        if not chunk:
            break
        if len(buf) < MAX_STDERR_BYTES:
            remaining = MAX_STDERR_BYTES - len(buf)
            buf.extend(chunk[:remaining])
    return bytes(buf)


async def _terminate_process(process, stderr_task=None):
    """Ensure a child subprocess and its stderr reader are cleanly terminated and reaped."""
    if process.returncode is None:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), timeout=5)
        except asyncio.TimeoutError:
            process.kill()
            await process.wait()
    if stderr_task is not None and not stderr_task.done():
        stderr_task.cancel()
        try:
            await stderr_task
        except asyncio.CancelledError:
            pass


async def _stream_request_to_stdin(req, process, parse_refs=False):
    """Stream raw or gzip-encoded request body into process.stdin with backpressure."""
    is_gzip = (req.get_header('content-encoding') or '').lower() == 'gzip'
    decomp = zlib.decompressobj(16 + zlib.MAX_WBITS) if is_gzip else None
    header_buf = bytearray()
    header_done = not parse_refs
    refs_updated = []
    pipe_open = True

    async def _write_chunk(data):
        nonlocal header_done, refs_updated, pipe_open
        if not data:
            return True
        if not header_done:
            header_buf.extend(data)
            if _has_ref_flush(header_buf) or len(header_buf) >= MAX_REF_HEADER_BYTES:
                refs_updated = _parse_commit(bytes(header_buf))
                header_done = True
                header_buf.clear()
        try:
            process.stdin.write(data)
            await process.stdin.drain()
        except (BrokenPipeError, ConnectionResetError):
            pipe_open = False
            return False
        return True

    while True:
        chunk = await req.stream.read(CHUNK_SIZE_BYTES)
        if not chunk:
            break
        data = decomp.decompress(chunk) if decomp is not None else chunk
        if not await _write_chunk(data):
            break

    if pipe_open and decomp is not None:
        await _write_chunk(decomp.flush())

    if not header_done and header_buf:
        refs_updated = _parse_commit(bytes(header_buf))
        header_buf.clear()

    if not process.stdin.is_closing():
        process.stdin.close()

    return refs_updated


async def _stream_process_stdout(
    process, stderr_task, dataset, service, logger, result_state=None
):
    """Stream process.stdout, reap the process, and terminate it on early abort."""
    try:
        while True:
            chunk = await process.stdout.read(CHUNK_SIZE_BYTES)
            if not chunk:
                break
            yield chunk
        returncode = await process.wait()
        stderr_output = await stderr_task
        if result_state is not None:
            result_state['returncode'] = returncode
        if returncode != 0:
            logger.error(
                '%s failed for dataset %s (exit %s): %s',
                service,
                dataset,
                returncode,
                stderr_output.decode(errors='replace').strip(),
            )
    finally:
        await _terminate_process(process, stderr_task)


async def _run_git_rpc(
    req, resp, dataset, dataset_path, service, logger, parse_refs=False
):
    """Spawn a stateless-rpc git subprocess, stream stdin, and attach stdout stream."""
    process = await asyncio.create_subprocess_exec(
        service,
        '--stateless-rpc',
        dataset_path,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    stderr_task = asyncio.create_task(_drain_stderr(process.stderr))
    try:
        refs_updated = await _stream_request_to_stdin(
            req, process, parse_refs=parse_refs
        )
    except zlib.error:
        await _terminate_process(process, stderr_task)
        resp.status = falcon.HTTP_BAD_REQUEST
        return None
    except Exception:
        await _terminate_process(process, stderr_task)
        raise

    result_state = {'returncode': None}
    resp.stream = _stream_process_stdout(
        process,
        stderr_task,
        dataset,
        service,
        logger,
        result_state=result_state,
    )
    resp.status = falcon.HTTP_OK
    return refs_updated, result_state


def _check_git_access(req, dataset, write=False):
    """Validate HTTP token has access to the requested dataset."""
    user = 'user' in req.context and req.context['user'] or None
    # Check that this request includes the correct token
    if (
        user != None
        and 'dataset:git:read' in user['scopes']
        and user['dataset'] == dataset
    ):
        if write and 'dataset:git:write' not in user['scopes']:
            return False
        return True
    else:
        return False


def _handle_failed_access(req, resp):
    """Attach errors to the resp if auth failed."""
    user = 'user' in req.context and req.context['user'] or None
    # No user = unauthorized, otherwise token is present with the wrong scope/grant
    if user == None:
        resp.data = b'Authentication required for git access'
        resp.status = falcon.HTTP_UNAUTHORIZED
    else:
        resp.data = b'You do not have permission to access this dataset'
        resp.status = falcon.HTTP_FORBIDDEN


class GitRefsResource:
    """/info/refs returns current state for either git-receive-pack or git-upload-pack"""

    def __init__(self, store):
        self.store = store
        self.logger = logging.getLogger('datalad_service.' + __name__)

    async def on_get(self, req, resp, worker, dataset):
        # Make sure load balancers and other proxies do not cache this
        resp.cache_control = cache_control
        resp.set_header('Expires', expires)
        resp.set_header('WWW-Authenticate', 'Basic realm="dataset git repo"')
        if not _check_git_access(req, dataset):
            return _handle_failed_access(req, resp)
        if dataset:
            dataset_path = self.store.get_dataset_path(dataset)
            if not os.path.isdir(dataset_path):
                resp.status = falcon.HTTP_NOT_FOUND
                return
            service = req.get_param('service', required=True)
            if service == 'git-receive-pack' or service == 'git-upload-pack':
                # Prefix is line length as hex followed by service name to start
                if service == 'git-receive-pack':
                    prefix = b'001f# service=git-receive-pack\n0000'
                elif service == 'git-upload-pack':
                    prefix = b'001e# service=git-upload-pack\n0000'
                # git-receive-pack or git-upload-pack handle the other requests
                process = await asyncio.create_subprocess_exec(
                    service,
                    '--advertise-refs',
                    '--stateless-rpc',
                    dataset_path,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                stdout, stderr = await process.communicate()
                if process.returncode != 0:
                    self.logger.error(
                        '%s --advertise-refs failed for dataset %s (exit %s): %s',
                        service,
                        dataset,
                        process.returncode,
                        stderr.decode(errors='replace').strip(),
                    )
                    resp.status = falcon.HTTP_INTERNAL_SERVER_ERROR
                    return
                resp.content_type = f'application/x-{service}-advertisement'
                resp.data = prefix + stdout
                resp.status = falcon.HTTP_OK
            else:
                resp.status = falcon.HTTP_UNPROCESSABLE_ENTITY
        else:
            resp.status = falcon.HTTP_UNPROCESSABLE_ENTITY


class GitReceiveResource:
    """/git-receive-pack is used to receive pushes"""

    def __init__(self, store):
        self.store = store
        self.logger = logging.getLogger('datalad_service.' + __name__)

    async def on_post(self, req, resp, worker, dataset):
        resp.cache_control = cache_control
        resp.set_header('Expires', expires)
        resp.set_header('WWW-Authenticate', 'Basic realm="dataset git repo"')
        resp.content_type = 'application/x-git-receive-pack-result'
        if not _check_git_access(req, dataset, write=True):
            return _handle_failed_access(req, resp)
        if dataset:
            dataset_path = self.store.get_dataset_path(dataset)
            if not os.path.isdir(dataset_path):
                resp.status = falcon.HTTP_NOT_FOUND
                return
            rpc_result = await _run_git_rpc(
                req,
                resp,
                dataset,
                dataset_path,
                'git-receive-pack',
                self.logger,
                parse_refs=True,
            )
            if rpc_result is None:
                return
            refs_updated, result_state = rpc_result

            # After this request finishes successfully, log it to the OpenNeuro API
            async def schedule_git_event():
                if result_state.get('returncode') != 0 or not refs_updated:
                    return
                try:
                    await on_head(dataset_path)
                    token = req.context.get('token')
                    for new_commit, new_ref in refs_updated:
                        await asyncio.to_thread(
                            log_git_event, dataset, new_commit, new_ref, token
                        )
                except Exception as e:
                    sentry_id = sentry_sdk.capture_exception(e)
                    self.logger.exception(
                        'Error in post-push git event handling for dataset %s (sentry %s)',
                        dataset,
                        sentry_id,
                    )

            resp.schedule(schedule_git_event)
        else:
            resp.status = falcon.HTTP_UNPROCESSABLE_ENTITY


class GitUploadResource:
    """/git-upload-pack serves git fetch requests"""

    def __init__(self, store):
        self.store = store
        self.logger = logging.getLogger('datalad_service.' + __name__)

    async def on_post(self, req, resp, worker, dataset):
        resp.cache_control = cache_control
        resp.set_header('Expires', expires)
        resp.set_header('WWW-Authenticate', 'Basic realm="dataset git repo"')
        resp.content_type = 'application/x-git-upload-pack-result'
        if not _check_git_access(req, dataset):
            return _handle_failed_access(req, resp)
        if dataset:
            dataset_path = self.store.get_dataset_path(dataset)
            if not os.path.isdir(dataset_path):
                resp.status = falcon.HTTP_NOT_FOUND
                return
            await _run_git_rpc(
                req,
                resp,
                dataset,
                dataset_path,
                'git-upload-pack',
                self.logger,
                parse_refs=False,
            )
        else:
            resp.status = falcon.HTTP_UNPROCESSABLE_ENTITY
