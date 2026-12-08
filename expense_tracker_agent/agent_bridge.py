# expense_tracker_agent/agent_bridge.py
import asyncio
import threading
import uuid
from typing import Optional

from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService

from expense_tracker_agent.agent import root_agent

_APP_NAME = "expense_tracker_dash"
_USER_ID = "dash_user"
_SESSION_ID = "dash_session"

_loop: Optional[asyncio.AbstractEventLoop] = None
_runner: Optional[Runner] = None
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


async def _ensure_session(runner: Runner, session_id: str = _SESSION_ID) -> None:
    existing = await runner.session_service.get_session(
        app_name=_APP_NAME, user_id=_USER_ID, session_id=session_id
    )
    if existing is None:
        await runner.session_service.create_session(
            app_name=_APP_NAME, user_id=_USER_ID, session_id=session_id
        )


async def _send_message(message: str, session_id: str = _SESSION_ID) -> str:
    from google.genai.types import Content, Part
    runner = _get_runner()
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
        global _runner
        _runner = None  # discard session with stale unresponded message
        raise
    return response_text or "Done."


def chat(message: str) -> str:
    with _lock:
        loop = _get_loop()
        future = asyncio.run_coroutine_threadsafe(_send_message(message), loop)
        return future.result(timeout=60)


class AgentStillRunning(RuntimeError):
    """The agent did not stop after a timeout, so it may still save an expense."""


async def _send_once(message: str, started: threading.Event, done: threading.Event) -> str:
    """One conversation in its own session, removed afterwards, so it never mixes with the chat."""
    started.set()
    session_id = f"once_{uuid.uuid4().hex}"
    runner = _get_runner()
    try:
        return await _send_message(message, session_id)
    finally:
        try:
            await runner.session_service.delete_session(
                app_name=_APP_NAME, user_id=_USER_ID, session_id=session_id
            )
        except Exception:
            pass  # a leftover empty session is harmless
        done.set()


def exclusive() -> threading.RLock:
    """Hold this while a request must be the only one talking to the agent and saving expenses."""
    return _lock


def chat_once(message: str, timeout: float = 25, settle: float = 5) -> str:
    """Ask the agent one thing without using the shared chat session (Shortcut endpoint).

    The timeout stays well under what an iOS Shortcut waits for. After a timeout the run is
    cancelled and we wait up to `settle` seconds until it has really stopped; if it has not,
    AgentStillRunning is raised so the caller does not save the same expense a second time.
    """
    with _lock:
        started, done = threading.Event(), threading.Event()
        loop = _get_loop()
        future = asyncio.run_coroutine_threadsafe(_send_once(message, started, done), loop)
        try:
            return future.result(timeout=timeout)
        except BaseException:
            future.cancel()
            if not done.wait(settle):
                # Cancelled before it ever started: its body will never run. Otherwise it is
                # running and may still call add_expense.
                if started.is_set():
                    raise AgentStillRunning("the agent is still running after the timeout") from None
            raise
