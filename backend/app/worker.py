"""Celery worker: `celery -A app.worker.celery_app worker`."""
import logging

from celery import Celery

from .config import get_settings

settings = get_settings()
logging.basicConfig(level=logging.INFO)
celery_app = Celery("agentos", broker=settings.redis_url or "redis://localhost:6379/0", backend=settings.redis_url or "redis://localhost:6379/0")
celery_app.conf.update(task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1, task_track_started=True,
                       task_time_limit=3600, task_soft_time_limit=3300, broker_connection_retry_on_startup=True)


@celery_app.task(name="agentos.run_execution", bind=True, max_retries=0)
def run_execution_task(self, execution_id: str):
    # acks_late + replay checkpoints: if a worker dies mid-run, the task is redelivered and resumes
    from .engine.runner import run_execution

    run_execution(execution_id)
    return execution_id


@celery_app.task(name="agentos.run_evaluation")
def run_evaluation_task(run_id: int):
    from .services.evaluation import execute_evaluation_run

    execute_evaluation_run(run_id)
