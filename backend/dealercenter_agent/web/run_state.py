"""Shared Live Run session state — extracted out of app.py so a second
endpoint (Flowhub's live-run, in integrations_flowhub.py) can reuse the
same RUNS/_ACTIVE_RUN_ID/_broadcast machinery without a circular import:
app.py already imports integrations_flowhub's router, so
integrations_flowhub.py importing back from app.py would cycle."""

import asyncio
import queue
import threading

from fastapi import WebSocket


class RunState:
    def __init__(self):
        self.clients: list[WebSocket] = []
        self.mfa_waiter = None
        # Present for every session now, pipeline or Inspector — every
        # run ends by staying open for live click-to-interact/inspect on
        # whatever page it stopped on (see runner.py's _interactive_loop).
        self.commands: "queue.Queue[dict]" = queue.Queue()
        self.stop_event: threading.Event = threading.Event()


RUNS: dict[str, RunState] = {}
_MAIN_LOOP: asyncio.AbstractEventLoop | None = None

# Only one browser session (pipeline run or Inspector) is allowed to be
# active at a time. Running two concurrently against the same account
# was the actual cause of a real bug: both wrote to the same
# .auth_state.json file at once, and the frontend's single screencast
# image/log panel can't tell two sessions' frames/logs apart anyway —
# they just interleaved, which is what looked like a broken login.
_ACTIVE_RUN_ID: str | None = None


def active_session_running() -> bool:
    if _ACTIVE_RUN_ID is None:
        return False
    state = RUNS.get(_ACTIVE_RUN_ID)
    return state is not None and not state.stop_event.is_set()


def set_main_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _MAIN_LOOP
    _MAIN_LOOP = loop


def claim_active_run(run_id: str) -> None:
    global _ACTIVE_RUN_ID
    _ACTIVE_RUN_ID = run_id


def _broadcast(run_id: str, payload: dict) -> None:
    """Called from the pipeline's background thread — hops onto the main
    asyncio loop to actually send, since WebSocket.send_json is a
    coroutine and this thread doesn't have its own event loop."""
    state = RUNS.get(run_id)
    if not state or _MAIN_LOOP is None:
        return
    for ws in list(state.clients):
        asyncio.run_coroutine_threadsafe(_safe_send(ws, payload), _MAIN_LOOP)


async def _safe_send(ws: WebSocket, payload: dict) -> None:
    try:
        await ws.send_json(payload)
    except Exception:
        pass  # client may have disconnected mid-run
