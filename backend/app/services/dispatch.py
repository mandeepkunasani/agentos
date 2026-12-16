"""Hand executions to a worker: Celery (production), a background thread (local dev) or inline (tests)."""
import threading

from ..config import get_settings

settings = get_settings()


def enqueue(execution_id: str) -> str:
    mode = settings.execution_mode
    if mode == "celery":
        from ..worker import run_execution_task

        return run_execution_task.delay(execution_id).id
    from ..engine.runner import run_execution

    if mode == "inline":
        run_execution(execution_id)
        return "inline"
    threading.Thread(target=run_execution, args=(execution_id,), daemon=True, name=f"exec-{execution_id[:8]}").start()
    return "thread"
