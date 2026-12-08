# tests/test_agent_bridge.py
import unittest
from unittest.mock import AsyncMock, MagicMock, patch

import expense_tracker_agent.agent_bridge as bridge


def _failing_run_async(exc):
    """Return a callable that produces an async generator raising `exc` on first iteration."""
    async def _gen(*args, **kwargs):
        raise exc
        yield  # makes it an async generator
    return _gen


def _succeeding_run_async(text="Done."):
    """Return a callable that produces an async generator yielding one text event."""
    async def _gen(*args, **kwargs):
        event = MagicMock()
        event.content.parts = [MagicMock(text=text)]
        yield event
    return _gen


def _make_mock_runner(run_async_fn):
    session_service = MagicMock()
    session_service.get_session = AsyncMock(return_value=MagicMock())
    runner = MagicMock()
    runner.session_service = session_service
    runner.run_async = run_async_fn
    return runner, session_service


class TestAgentBridgeSessionReset(unittest.TestCase):
    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    def test_runner_reset_to_none_on_exception(self):
        """When run_async raises, _runner must be reset to None to prevent stale session replay."""
        mock_runner, mock_ss = _make_mock_runner(_failing_run_async(RuntimeError("rate limit")))

        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=mock_runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=mock_ss):
            with self.assertRaises(RuntimeError):
                bridge.chat("9.99 at Aldi for Medjool Dates")

        self.assertIsNone(bridge._runner,
                          "_runner must be None after an exception so next call gets a fresh session")

    def test_runner_not_reset_on_success(self):
        """On a successful call, _runner must remain set (session reuse)."""
        mock_runner, mock_ss = _make_mock_runner(_succeeding_run_async("Added expense."))

        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=mock_runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=mock_ss):
            result = bridge.chat("5 coffee")

        self.assertIsNotNone(bridge._runner,
                             "_runner must stay set after a successful call")
        self.assertEqual(result, "Added expense.")

    def test_exception_type_is_preserved(self):
        """The original exception type must propagate unchanged through chat()."""
        class FakeRateLimitError(Exception):
            pass

        mock_runner, mock_ss = _make_mock_runner(_failing_run_async(FakeRateLimitError("quota")))

        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=mock_runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=mock_ss):
            with self.assertRaises(FakeRateLimitError):
                bridge.chat("test")


class TestAgentBridgeMessages(unittest.TestCase):
    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    @staticmethod
    def _events(*events):
        async def _gen(*args, **kwargs):
            for e in events:
                yield e
        return _gen

    @staticmethod
    def _event(*texts):
        event = MagicMock()
        event.content.parts = [MagicMock(text=t) for t in texts]
        return event

    def _send(self, run_async_fn, message="hi"):
        import asyncio
        runner, session_service = _make_mock_runner(run_async_fn)
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService",
                   return_value=session_service):
            return asyncio.run(bridge._send_message(message)), runner, session_service

    def test_concatenates_text_across_parts_and_events(self):
        events = self._events(self._event("Added ", "expense. "), self._event("Total: 5"))
        text, _, _ = self._send(events)
        self.assertEqual(text, "Added expense. Total: 5")

    def test_returns_done_when_no_text_produced(self):
        text, _, _ = self._send(self._events())
        self.assertEqual(text, "Done.")

    def test_ignores_events_without_content_or_text(self):
        no_content = MagicMock()
        no_content.content = None
        empty_part = MagicMock()
        empty_part.content.parts = [MagicMock(text="")]
        no_parts = MagicMock()
        no_parts.content.parts = []
        text, _, _ = self._send(self._events(no_content, empty_part, no_parts, self._event("ok")))
        self.assertEqual(text, "ok")

    def test_sends_user_message_with_fixed_ids(self):
        captured = {}

        async def _gen(*args, **kwargs):
            captured.update(kwargs)
            return
            yield

        self._send(_gen, message="coffee 3")
        self.assertEqual(captured["user_id"], bridge._USER_ID)
        self.assertEqual(captured["session_id"], bridge._SESSION_ID)
        message = captured["new_message"]
        self.assertEqual(message.role, "user")
        self.assertEqual(message.parts[0].text, "coffee 3")


class TestAgentBridgeSession(unittest.TestCase):
    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    def test_creates_session_when_missing(self):
        import asyncio
        runner = MagicMock()
        runner.session_service.get_session = AsyncMock(return_value=None)
        runner.session_service.create_session = AsyncMock()
        asyncio.run(bridge._ensure_session(runner))
        runner.session_service.create_session.assert_awaited_once_with(
            app_name=bridge._APP_NAME, user_id=bridge._USER_ID, session_id=bridge._SESSION_ID
        )

    def test_reuses_existing_session(self):
        import asyncio
        runner = MagicMock()
        runner.session_service.get_session = AsyncMock(return_value=MagicMock())
        runner.session_service.create_session = AsyncMock()
        asyncio.run(bridge._ensure_session(runner))
        runner.session_service.create_session.assert_not_awaited()

    def test_runner_is_created_once_and_cached(self):
        with patch("expense_tracker_agent.agent_bridge.Runner") as runner_cls, \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService"):
            first = bridge._get_runner()
            second = bridge._get_runner()
        self.assertIs(first, second)
        runner_cls.assert_called_once()
        self.assertEqual(runner_cls.call_args.kwargs["app_name"], bridge._APP_NAME)


class TestAgentBridgeLoop(unittest.TestCase):
    def setUp(self):
        import threading

        original_loop = bridge._loop
        threads = []

        def make_thread(*args, **kwargs):
            thread = threading.Thread(*args, **kwargs)
            threads.append((kwargs["target"].__self__, thread))
            return thread

        def cleanup():
            try:
                for loop, thread in threads:
                    if thread.ident is not None:
                        loop.call_soon_threadsafe(loop.stop)
                        thread.join(timeout=5)
                        self.assertFalse(thread.is_alive(), "Background loop did not stop")
                    loop.close()
            finally:
                bridge._loop = original_loop

        self.addCleanup(cleanup)
        bridge._loop = None
        threading_patch = patch.object(bridge, "threading")
        mock_threading = threading_patch.start()
        self.addCleanup(threading_patch.stop)
        mock_threading.Thread.side_effect = make_thread

    def test_loop_is_reused_while_open(self):
        first = bridge._get_loop()
        self.assertIs(first, bridge._get_loop())
        import threading
        ready = threading.Event()
        first.call_soon_threadsafe(ready.set)
        self.assertTrue(ready.wait(timeout=5), "Background loop did not start")

    def test_new_loop_created_when_previous_is_closed(self):
        import asyncio
        closed = asyncio.new_event_loop()
        closed.close()
        bridge._loop = closed
        fresh = bridge._get_loop()
        self.assertIsNot(fresh, closed)
        self.assertFalse(fresh.is_closed())

    def test_chat_runs_on_background_loop_and_returns_text(self):
        async def fake_send(message):
            return f"echo:{message}"

        with patch.object(bridge, "_send_message", fake_send):
            self.assertEqual(bridge.chat("hello"), "echo:hello")


if __name__ == "__main__":
    unittest.main()


class TestChatOnce(unittest.TestCase):
    """chat_once: a one-off conversation (Shortcut endpoint) that never touches the chat session."""

    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    def _run(self, text="Added."):
        seen = []

        async def run_async(user_id, session_id, new_message):
            seen.append(session_id)
            event = MagicMock()
            event.content.parts = [MagicMock(text=text)]
            yield event

        session_service = MagicMock()
        session_service.get_session = AsyncMock(return_value=None)
        session_service.create_session = AsyncMock()
        session_service.delete_session = AsyncMock()
        runner = MagicMock()
        runner.session_service = session_service
        runner.run_async = run_async
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=session_service):
            first = bridge.chat_once("4 beer")
            second = bridge.chat_once("5 beer")
        return first, second, seen, session_service

    def test_returns_the_reply(self):
        first, _second, _seen, _ss = self._run("Added.")
        self.assertEqual(first, "Added.")

    def test_each_call_uses_its_own_session_not_the_chat_session(self):
        _f, _s, seen, _ss = self._run()
        self.assertEqual(len(set(seen)), 2)
        self.assertNotIn(bridge._SESSION_ID, seen)

    def test_the_throwaway_session_is_deleted_afterwards(self):
        _f, _s, seen, ss = self._run()
        deleted = [c.kwargs["session_id"] for c in ss.delete_session.call_args_list]
        self.assertEqual(deleted, seen)

    def test_the_session_is_deleted_even_when_the_run_fails(self):
        runner, ss = _make_mock_runner(_failing_run_async(RuntimeError("503")))
        ss.create_session = AsyncMock()
        ss.delete_session = AsyncMock()
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=ss):
            with self.assertRaises(RuntimeError):
                bridge.chat_once("4 beer")
        self.assertEqual(ss.delete_session.await_count, 1)


class TestChatOnceTimeout(unittest.TestCase):
    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    def _runner(self, run_async):
        ss = MagicMock()
        ss.get_session = AsyncMock(return_value=None)
        ss.create_session = AsyncMock()
        ss.delete_session = AsyncMock()
        runner = MagicMock()
        runner.session_service = ss
        runner.run_async = run_async
        return runner, ss

    def test_timeout_waits_until_the_agent_has_stopped(self):
        import asyncio

        async def slow(user_id, session_id, new_message):
            await asyncio.sleep(30)
            yield MagicMock()
        runner, ss = self._runner(slow)
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=ss):
            with self.assertRaises(TimeoutError):
                bridge.chat_once("4 beer", timeout=0.2)
        # the run was cancelled and has finished (its session cleanup ran) before we got control back
        self.assertEqual(ss.delete_session.await_count, 1)

    def test_agent_that_cannot_be_stopped_raises_agent_still_running(self):
        import time

        async def blocking(user_id, session_id, new_message):
            time.sleep(1.0)  # blocks the loop, like a long synchronous tool call
            yield MagicMock()
        runner, ss = self._runner(blocking)
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=ss):
            with self.assertRaises(bridge.AgentStillRunning):
                bridge.chat_once("4 beer", timeout=0.2, settle=0.1)
        time.sleep(1.2)  # let the blocked run end before the next test


class TestChatOnceEdgeCases(unittest.TestCase):
    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    def test_chat_once_can_run_while_the_caller_holds_the_exclusive_lock(self):
        runner, ss = _make_mock_runner(_succeeding_run_async("ok"))
        ss.create_session = AsyncMock()
        ss.delete_session = AsyncMock()
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=ss):
            with bridge.exclusive():  # a plain Lock would deadlock here
                self.assertEqual(bridge.chat_once("4 beer", timeout=2), "ok")

    def test_a_run_still_queued_at_the_timeout_counts_as_unsafe_and_never_runs(self):
        import asyncio
        import time

        calls = []

        async def run_async(user_id, session_id, new_message):
            calls.append(session_id)
            event = MagicMock()
            event.content.parts = [MagicMock(text="ok")]
            yield event

        async def block_the_loop():
            time.sleep(0.6)

        blocker = asyncio.run_coroutine_threadsafe(block_the_loop(), bridge._get_loop())
        time.sleep(0.05)  # the loop is now blocked; the run and its cancel queue up behind it
        runner, ss = _make_mock_runner(run_async)
        ss.create_session = AsyncMock()
        ss.delete_session = AsyncMock()
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=ss):
            with self.assertRaises(bridge.AgentStillRunning):
                bridge.chat_once("4 beer", timeout=0.1, settle=0.1)
            blocker.result(timeout=3)
            time.sleep(0.2)
            self.assertEqual(calls, [])  # the cancelled run never started
            self.assertEqual(bridge.chat_once("5 beer", timeout=2), "ok")  # and the agent is usable again

    def test_agent_stays_busy_while_an_unstoppable_run_continues(self):
        import time

        async def blocking(user_id, session_id, new_message):
            time.sleep(0.8)
            yield MagicMock()

        runner, ss = _make_mock_runner(blocking)
        ss.create_session = AsyncMock()
        ss.delete_session = AsyncMock()
        with patch("expense_tracker_agent.agent_bridge.Runner", return_value=runner), \
             patch("expense_tracker_agent.agent_bridge.InMemorySessionService", return_value=ss):
            with self.assertRaises(bridge.AgentStillRunning):
                bridge.chat_once("4 beer", timeout=0.2, settle=0.1)
            with self.assertRaises(bridge.AgentStillRunning):
                bridge.chat_once("5 beer", timeout=0.2, settle=0.1)
            with self.assertRaises(bridge.AgentStillRunning):
                bridge.chat("6 beer")
            time.sleep(1.0)  # the old run ends
            runner.run_async = _succeeding_run_async("ok")
            self.assertEqual(bridge.chat_once("7 beer", timeout=2), "ok")


class TestWhichAgentRuns(unittest.TestCase):
    def setUp(self):
        bridge._runner = None
        bridge._once_runner = None

    def tearDown(self):
        bridge._runner = None
        bridge._once_runner = None

    def _agents_used(self, call):
        agents = []

        def make_runner(agent, app_name, session_service):
            agents.append(agent)
            runner, _ss = _make_mock_runner(_succeeding_run_async("ok"))
            runner.session_service.create_session = AsyncMock()
            runner.session_service.delete_session = AsyncMock()
            return runner

        with patch("expense_tracker_agent.agent_bridge.Runner", side_effect=make_runner):
            call()
        return agents

    def test_chat_uses_the_full_agent(self):
        from expense_tracker_agent.agent import root_agent
        self.assertEqual(self._agents_used(lambda: bridge.chat("5 beer")), [root_agent])

    def test_chat_once_uses_the_add_only_agent(self):
        from expense_tracker_agent.agent import shortcut_agent
        self.assertEqual(self._agents_used(lambda: bridge.chat_once("5 beer", timeout=2)), [shortcut_agent])
