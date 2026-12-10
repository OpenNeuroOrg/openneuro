import asyncio
import subprocess


async def run_check(command, dataset_path, env=None):
    """Helper to run an async command and check for failure."""
    kwargs = {
        'cwd': dataset_path,
        'stdout': asyncio.subprocess.PIPE,
        'stderr': asyncio.subprocess.PIPE,
    }
    if env:
        kwargs['env'] = env
    process = await asyncio.create_subprocess_exec(*command, **kwargs)
    try:
        stdout, stderr = await process.communicate()
    except BaseException:
        if process.returncode is None:
            process.terminate()
            try:
                await asyncio.wait_for(process.wait(), timeout=5)
            except asyncio.TimeoutError:
                process.kill()
                await process.wait()
        raise
    if process.returncode != 0:
        raise subprocess.CalledProcessError(process.returncode, command, stdout, stderr)
    return stdout.decode('utf-8', errors='replace')
