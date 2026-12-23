"""RQ worker for one org's Flowhub run queue — processes that org's
queued integration runs one at a time, headless. Each org gets its own
container running this script with FLOWHUB_WORKER_TENANT_ID set, so one
org's browser session never shares a process with another's.

    FLOWHUB_WORKER_TENANT_ID=7 PYTHONPATH=. venv/bin/python scripts/run_integration_worker.py
"""
import os
from pathlib import Path

from dotenv import load_dotenv
from rq import SimpleWorker

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from dealercenter_agent.queue.connection import get_flowhub_run_queue  # noqa: E402

if __name__ == "__main__":
    tenant_id = int(os.environ["FLOWHUB_WORKER_TENANT_ID"])
    queue = get_flowhub_run_queue(tenant_id)
    SimpleWorker([queue], connection=queue.connection).work()
