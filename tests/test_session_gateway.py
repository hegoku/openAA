import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_service.gateway import GatewayHandler, SessionManager
from agent_service.protocol import (
    AgentAskUserPayload,
    AgentMessagePayload,
    ClientCommandEnvelope,
    SessionPhase,
    UserPrompt,
)


class RecordingEmitter:
    def __init__(self):
        self.events = []

    async def emit(self, event_type, payload):
        self.events.append((event_type, payload))
        return None


class FakeSession:
    def __init__(self, thread_id: str):
        self.thread_id = thread_id
        self.models_banner = "fake"
        self.closed = False
        self.feedbacks = []
        self.calls = []
        self._phase = SessionPhase(
            thread_id=thread_id,
            status="needs_input",
            message_latest_idx=0,
        )

    async def close(self):
        self.closed = True

    async def refresh_phase(self):
        return self._phase

    async def submit_user_message(self, text, on_event=None):
        self.calls.append(("submit_user_message", text))
        self._phase = SessionPhase(
            thread_id=self.thread_id,
            status="resumable",
            message_latest_idx=1,
        )
        if on_event is not None:
            await on_event()
        return self._phase

    async def resume(self, on_event=None):
        self.calls.append(("resume", None))
        if on_event is not None:
            await on_event()
        self._phase = SessionPhase(
            thread_id=self.thread_id,
            status="completed",
            message_latest_idx=2,
        )
        return self._phase

    async def answer_user(self, text, on_event=None):
        del on_event
        self.calls.append(("answer_user", text))
        self._phase = SessionPhase(
            thread_id=self.thread_id,
            status="completed",
            message_latest_idx=3,
        )
        return self._phase

    async def add_feedback(self, text):
        self.feedbacks.append(text)

    async def list_checkpoint_history(self):
        if False:
            yield None


class FakeKernel:
    def __init__(self):
        self.started = False
        self.closed = False
        self.last_handler = None
        self.sessions = {}

    async def start(self):
        self.started = True

    async def close(self):
        self.closed = True

    async def open_session(self, *, handler, options):
        self.last_handler = handler
        session = self.sessions.get(options.thread_id)
        if session is None:
            session = FakeSession(options.thread_id)
            self.sessions[options.thread_id] = session
        return session


@pytest.mark.asyncio
async def test_gateway_handler_emits_public_user_message():
    emitter = RecordingEmitter()
    handler = GatewayHandler(emitter)

    await handler.notify_user("Build complete", attachments="report.md")

    assert len(emitter.events) == 1
    event_type, payload = emitter.events[0]
    assert event_type == "agent.message"
    assert isinstance(payload, AgentMessagePayload)
    assert payload.text == "Build complete"
    assert payload.attachments == ["report.md"]


@pytest.mark.asyncio
async def test_gateway_handler_emits_public_user_prompt(monkeypatch):
    emitter = RecordingEmitter()
    handler = GatewayHandler(emitter)
    monkeypatch.setattr(
        "agent_service.gateway.interrupt",
        lambda payload: payload,
    )

    result = await handler.ask_user("Need approval?", attachments=["plan.md"])

    assert len(emitter.events) == 1
    event_type, payload = emitter.events[0]
    assert event_type == "agent.ask_user"
    assert isinstance(payload, AgentAskUserPayload)
    assert payload.prompt == UserPrompt(text="Need approval?", attachments=["plan.md"])
    assert result["type"] == "ask_user"
    assert result["mode"] == "gateway"


@pytest.mark.asyncio
async def test_session_manager_fans_out_public_gateway_events_only():
    kernel = FakeKernel()
    manager = SessionManager(kernel=kernel)
    await manager.start()

    subscription = await manager.subscribe("thread-1")
    initial_snapshot = await subscription.get()

    assert initial_snapshot.type == "session.snapshot"
    assert initial_snapshot.payload["phase"]["status"] == "needs_input"

    await manager.dispatch(
        ClientCommandEnvelope(
            id="cmd-1",
            type="user.message",
            thread_id="thread-1",
            payload={"text": "Refactor planner"},
        )
    )

    run_started = await subscription.get()
    progress_one = await subscription.get()
    progress_two = await subscription.get()
    run_completed = await subscription.get()
    final_snapshot = await subscription.get()

    assert run_started.type == "run.started"
    assert progress_one.type == "run.progress"
    assert progress_two.type == "run.progress"
    assert run_completed.type == "run.completed"
    assert final_snapshot.type == "session.snapshot"
    assert final_snapshot.payload["phase"]["status"] == "completed"

    emitted_types = {
        initial_snapshot.type,
        run_started.type,
        progress_one.type,
        progress_two.type,
        run_completed.type,
        final_snapshot.type,
    }
    assert "agent.plan" not in emitted_types
    assert "agent.action" not in emitted_types
    assert "agent.observation" not in emitted_types
    assert isinstance(kernel.last_handler, GatewayHandler)
    assert kernel.sessions["thread-1"].calls == [
        ("submit_user_message", "Refactor planner"),
        ("resume", None),
    ]

    await subscription.close()
    await manager.close()


@pytest.mark.asyncio
async def test_session_manager_exposes_models_banner_and_resume_command():
    kernel = FakeKernel()
    manager = SessionManager(kernel=kernel)
    await manager.start()

    subscription = await manager.subscribe("thread-2")
    initial_snapshot = await subscription.get()

    assert initial_snapshot.type == "session.snapshot"
    assert await manager.models_banner("thread-2") == "fake"

    await manager.dispatch(
        ClientCommandEnvelope(
            id="cmd-2",
            type="session.resume",
            thread_id="thread-2",
            payload={},
        )
    )

    run_started = await subscription.get()
    progress = await subscription.get()
    run_completed = await subscription.get()
    final_snapshot = await subscription.get()

    assert run_started.type == "run.started"
    assert progress.type == "run.progress"
    assert run_completed.type == "run.completed"
    assert final_snapshot.payload["phase"]["status"] == "completed"
    assert kernel.sessions["thread-2"].calls == [("resume", None)]

    await subscription.close()
    await manager.close()
