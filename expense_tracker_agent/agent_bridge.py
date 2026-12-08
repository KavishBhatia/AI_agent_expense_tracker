# expense_tracker_agent/agent_bridge.py
import asyncio
import concurrent.futures
import threading
import uuid
from typing import Optional

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService

from expense_tracker_agent.agent import root_agent, shortcut_agent

_APP_NAME = "expense_tracker_dash"
_USER_ID = "dash_user"
_SESSION_ID = "dash_session"

_loop: Optional[asyncio.AbstractEventLoop] = None
_runner: Optional[Runner] = None
_once_runner: Optional[Runner] = None  # add-only agent for the Shortcut endpoint
_lock = threading.RLock()  # re-entrant: the Shortcut pipeline holds it around chat_once


def _get_runner() -> Runner:
    global _runner
    if _runner is None:
        session_service = InMemorySessionService()
        _runner = Runner(
            agent=root_agent,
            app_name=_APP_NAME,
            session_service=session_service,
        )
    return _runner


def _get_loop() -> asyncio.AbstractEventLoop:
    global _loop
    if _loop is None or _loop.is_closed():
        _loop = asyncio.new_event_loop()
        t = threading.Thread(target=_loop.run_forever, daemon=True)
        t.start()
    return _loop


def _get_once_runner() -> Runner:
    global _once_runner
    if _once_runner is None:
        _once_runner = Runner(
            agent=shortcut_agent,
            app_name=_APP_NAME,
            session_service=InMemorySessionService(),
        )
    return _once_runner


async def _ensure_session(runner: Runner, session_id: str = _SESSION_ID) -> None:
    existing = await runner.session_service.get_session(
        app_name=_APP_NAME, user_id=_USER_ID, session_id=session_id
    )
    if existing is None:
        await runner.session_service.create_session(
            app_name=_APP_NAME, user_id=_USER_ID, session_id=session_id
        )


async def _send_message(message: str, session_id: str = _SESSION_ID, once: bool = False) -> str:
    from google.genai.types import Content, Part
    runner = _get_once_runner() if once else _get_runner()
    await _ensure_session(runner, session_id)
    content = Content(role="user", parts=[Part(text=message)])
    response_text = ""
    try:
        async for event in runner.run_async(
            user_id=_USER_ID,
            session_id=session_id,
            new_message=content,
        ):
            if hasattr(event, "content") and event.content and event.content.parts:
                for part in event.content.parts:
                    if hasattr(part, "text") and part.text:
                        response_text += part.text
    except Exception:
        global _runner, _once_runner
        if once:
            _once_runner = None
        else:
            _runner = None  # discard session with stale unresponded message
        raise
    return response_text or "Done."


class AgentStillRunning(RuntimeError):
    """The agent did not stop after a timeout, so it may still save an expense."""


async def _send_once(message: str) -> str:
    """One conversation in its own session, removed afterwards, so it never mixes with the chat."""
    session_id = f"once_{uuid.uuid4().hex}"
    runner = _get_once_runner()
    try:
        return await _send_message(message, session_id, once=True)
    finally:
        try:
            await runner.session_service.delete_session(
                app_name=_APP_NAME, user_id=_USER_ID, session_id=session_id
            )
        except Exception:
            pass  # a leftover empty session is harmless


def exclusive() -> threading.RLock:
    """Hold this while a request must be the only one talking to the agent and saving expenses."""
    return _lock


_unfinished: Optional[threading.Event] = None  # set when the last timed-out run has really ended


def _run(make_coro, timeout: float, settle: float):
    """Run one agent conversation on the loop thread and wait for its result.

    Only one run at a time (the lock). After a timeout the run is cancelled and we wait up to
    `settle` seconds until its task has really ended. If it has not, the agent stays marked busy
    (every later call raises AgentStillRunning) until it does, so a run that is still working can
    never save an expense that a later request or fallback would also save.
    """
    global _unfinished
    with _lock:
        if _unfinished is not None and not _unfinished.is_set():
            raise AgentStillRunning("an earlier request is still running")
        _unfinished = None
        loop = _get_loop()
        result: "concurrent.futures.Future" = concurrent.futures.Future()
        done = threading.Event()
        created: list = []

        def start():
            task = loop.create_task(make_coro())
            created.append(task)

            def finished(t):
                done.set()
                if t.cancelled():
                    result.cancel()
                elif t.exception() is not None:
                    result.set_exception(t.exception())
                else:
                    result.set_result(t.result())

            task.add_done_callback(finished)

        loop.call_soon_threadsafe(start)
        try:
            return result.result(timeout=timeout)
        except BaseException:
            def cancel():
                for task in created:
                    task.cancel()

            loop.call_soon_threadsafe(cancel)  # runs after start(), so the task always exists
            if not done.wait(settle):
                _unfinished = done
                raise AgentStillRunning("the agent is still running after the timeout") from None
            raise


def chat(message: str) -> str:
    return _run(lambda: _send_message(message), timeout=60, settle=5)


def chat_once(message: str, timeout: float = 25, settle: float = 5) -> str:
    """Ask the agent one thing without using the shared chat session (Shortcut endpoint).

    The timeout stays well under what an iOS Shortcut waits for.
    """
    return _run(lambda: _send_once(message), timeout=timeout, settle=settle)
