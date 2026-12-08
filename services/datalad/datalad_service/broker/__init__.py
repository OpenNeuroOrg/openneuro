import sys

from taskiq import InMemoryBroker, SmartRetryMiddleware
from taskiq_redis import RedisAsyncResultBackend, RedisStreamBroker


from datalad_service import config
from datalad_service.broker.get_docker_scale import get_docker_scale
from datalad_service.broker.worker_middleware import WorkerMiddleware

# Raise idle timeout to 2 hours for longer running tasks (10 minutes default)
BROKER_IDLE_TIMEOUT = 2 * 60 * 60 * 1000

# Use InMemoryBroker to run during pytest
if 'pytest' in sys.modules:
    broker = InMemoryBroker()
else:
    redis_url = f'redis://{config.REDIS_HOST}:{config.REDIS_PORT}/8'
    worker_id = get_docker_scale()
    if worker_id is None:
        queue_name = 'taskiq'
    else:
        queue_name = f'worker-{worker_id}'

    result_backend = RedisAsyncResultBackend(
        redis_url=redis_url, result_ex_time=5000, **config.get_redis_connection_kwargs()
    )
    broker = (
        RedisStreamBroker(
            url=redis_url,
            queue_name=queue_name,
            idle_timeout=BROKER_IDLE_TIMEOUT,
            **config.get_redis_connection_kwargs(),
        )
        .with_result_backend(result_backend)
        .with_middlewares(
            WorkerMiddleware(worker_id),
            SmartRetryMiddleware(
                default_retry_count=3,
                default_delay=10,
                use_jitter=True,
                use_delay_exponent=True,
                max_delay_exponent=120,
            ),
        )
    )
