import asyncio
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_service.gateway import GatewayHandler, SessionManager
from agent_service.protocol import ClientCommandEnvelope, ServerEventEnvelope, SessionPhase
from agent_service.websocket_gateway import _ConnectionState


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
        self.last_options = None
        self.sessions = {}

    async def start(self):
        self.started = True

    async def close(self):
        self.closed = True

    async def open_session(self, *, handler, options):
        self.last_handler = handler
        self.last_options = options
        session = self.sessions.get(options.thread_id)
        if session is None:
            session = FakeSession(options.thread_id)
            self.sessions[options.thread_id] = session
        return session


class FakeWebSocket:
    def __init__(self):
        self.sent = asyncio.Queue()

    async def send(self, message):
        await self.sent.put(message)


def build_command(
    *,
    command_id: str,
    thread_id: str,
    command_type: str,
    payload: dict | None = None,
) -> str:
    return ClientCommandEnvelope(
        id=command_id,
        type=command_type,
        thread_id=thread_id,
        payload=payload or {},
    ).model_dump_json()


async def recv_event(websocket: FakeWebSocket) -> ServerEventEnvelope:
    return ServerEventEnvelope.model_validate(json.loads(await websocket.sent.get()))


@pytest.mark.asyncio
async def test_websocket_gateway_attaches_and_dispatches_session_events():
    kernel = FakeKernel()
    manager = SessionManager(kernel=kernel)
    websocket = FakeWebSocket()
    state = _ConnectionState(websocket=websocket, manager=manager)
    await manager.start()

    try:
        await state._handle_raw_message(
            build_command(
                command_id="cmd-attach",
                thread_id="thread-1",
                command_type="session.attach",
            )
        )
        snapshot = await recv_event(websocket)
        assert snapshot.type == "session.snapshot"
        assert snapshot.payload["phase"]["status"] == "needs_input"

        await state._handle_raw_message(
            build_command(
                command_id="cmd-message",
                thread_id="thread-1",
                command_type="user.message",
                payload={"text": "Refactor planner"},
            )
        )

        run_started = await recv_event(websocket)
        progress_one = await recv_event(websocket)
        progress_two = await recv_event(websocket)
        run_completed = await recv_event(websocket)
        final_snapshot = await recv_event(websocket)

        assert run_started.type == "run.started"
        assert progress_one.type == "run.progress"
        assert progress_two.type == "run.progress"
        assert run_completed.type == "run.completed"
        assert final_snapshot.type == "session.snapshot"
        assert final_snapshot.payload["phase"]["status"] == "completed"
        assert isinstance(kernel.last_handler, GatewayHandler)
        assert kernel.sessions["thread-1"].calls == [
            ("submit_user_message", "Refactor planner"),
            ("resume", None),
        ]
    finally:
        await state.close()
        await manager.close()


@pytest.mark.asyncio
async def test_websocket_gateway_fans_out_events_to_multiple_clients():
    kernel = FakeKernel()
    manager = SessionManager(kernel=kernel)
    websocket_one = FakeWebSocket()
    websocket_two = FakeWebSocket()
    state_one = _ConnectionState(websocket=websocket_one, manager=manager)
    state_two = _ConnectionState(websocket=websocket_two, manager=manager)
    await manager.start()

    try:
        attach_command = build_command(
            command_id="cmd-attach",
            thread_id="thread-shared",
            command_type="session.attach",
        )
        await state_one._handle_raw_message(attach_command)
        await state_two._handle_raw_message(attach_command)

        assert (await recv_event(websocket_one)).type == "session.snapshot"
        assert (await recv_event(websocket_two)).type == "session.snapshot"

        await state_one._handle_raw_message(
            build_command(
                command_id="cmd-message",
                thread_id="thread-shared",
                command_type="user.message",
                payload={"text": "Ship it"},
            )
        )

        first_client_types = [
            (await recv_event(websocket_one)).type,
            (await recv_event(websocket_one)).type,
            (await recv_event(websocket_one)).type,
            (await recv_event(websocket_one)).type,
            (await recv_event(websocket_one)).type,
        ]
        second_client_types = [
            (await recv_event(websocket_two)).type,
            (await recv_event(websocket_two)).type,
            (await recv_event(websocket_two)).type,
            (await recv_event(websocket_two)).type,
            (await recv_event(websocket_two)).type,
        ]

        assert first_client_types == [
            "run.started",
            "run.progress",
            "run.progress",
            "run.completed",
            "session.snapshot",
        ]
        assert second_client_types == [
            "run.started",
            "run.progress",
            "run.progress",
            "run.completed",
            "session.snapshot",
        ]
    finally:
        await state_one.close()
        await state_two.close()
        await manager.close()


@pytest.mark.asyncio
async def test_websocket_gateway_supports_ping_without_session_subscription():
    kernel = FakeKernel()
    manager = SessionManager(kernel=kernel)
    websocket = FakeWebSocket()
    state = _ConnectionState(websocket=websocket, manager=manager)

    try:
        await state._handle_raw_message(
            build_command(
                command_id="cmd-ping",
                thread_id="thread-ping",
                command_type="ping",
                payload={"nonce": "abc123"},
            )
        )
        event = await recv_event(websocket)

        assert event.type == "pong"
        assert event.thread_id == "thread-ping"
        assert event.payload["nonce"] == "abc123"
        assert kernel.sessions == {}
    finally:
        await state.close()
        await manager.close()
