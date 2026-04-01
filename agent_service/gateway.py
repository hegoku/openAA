from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import uuid4

from langgraph.types import interrupt
from pydantic import BaseModel

from interaction_handlers import UserInteractionHandler

from .kernel import AgentKernel, SessionOpenOptions
from .protocol import (
    AgentAskUserPayload,
    AgentMessagePayload,
    ClientCommandEnvelope,
    ErrorPayload,
    GatewayEventType,
    PingPayload,
    PongPayload,
    RunCompletedPayload,
    RunFailedPayload,
    RunProgressPayload,
    RunStartedPayload,
    ServerEventEnvelope,
    SessionAttachPayload,
    SessionCreatePayload,
    SessionPhase,
    SessionSnapshotPayload,
    UserAnswerPayload,
    UserFeedbackPayload,
    UserMessagePayload,
    UserPrompt,
)
from .session import AgentSession


class GatewayEventSink(Protocol):
    async def emit(
        self,
        event_type: GatewayEventType | str,
        payload: BaseModel | dict[str, Any],
    ) -> ServerEventEnvelope:
        """Publish one public gateway event."""


@dataclass
class SessionSubscription:
    thread_id: str
    subscriber_id: str
    queue: asyncio.Queue[ServerEventEnvelope]
    _close_callback: Callable[[str], Awaitable[None]] = field(repr=False)

    async def get(self) -> ServerEventEnvelope:
        return await self.queue.get()

    async def close(self) -> None:
        await self._close_callback(self.subscriber_id)

    def __aiter__(self) -> AsyncIterator[ServerEventEnvelope]:
        return self.events()

    async def events(self) -> AsyncIterator[ServerEventEnvelope]:
        while True:
            yield await self.get()


class GatewayHandler(UserInteractionHandler):
    """User-facing interaction bridge for all transport adapters."""

    def __init__(self, emitter: GatewayEventSink):
        self.emitter = emitter

    async def ask_user(self, text: str, attachments: str | list[str] | None = None) -> str:
        prompt = UserPrompt(text=text, attachments=attachments)
        await self.emitter.emit("agent.ask_user", AgentAskUserPayload(prompt=prompt))
        return interrupt(
            {
                "type": "ask_user",
                "content": prompt.text,
                "attachments": prompt.attachments,
                "mode": "gateway",
            }
        )

    async def notify_user(self, text: str, attachments: str | list[str] | None = None) -> None:
        await self.emitter.emit(
            "agent.message",
            AgentMessagePayload(text=text, attachments=attachments),
        )


class SessionActor(GatewayEventSink):
    """Owns one live agent session and serializes commands for a thread."""

    def __init__(
        self,
        *,
        kernel: AgentKernel,
        thread_id: str,
        entrypoint: str = "gateway",
        checkpoint_id: str | None = None,
        callbacks_factory: Callable[[str], list[Any]] | None = None,
        subscriber_queue_size: int = 100,
    ):
        self.kernel = kernel
        self.thread_id = thread_id
        self.entrypoint = entrypoint
        self.checkpoint_id = checkpoint_id
        self.callbacks_factory = callbacks_factory or (lambda _thread_id: [])
        self.subscriber_queue_size = subscriber_queue_size

        self._phase = SessionPhase(
            thread_id=thread_id,
            status="needs_input",
            message_latest_idx=0,
        )
        self._seq = 0
        self._session: AgentSession | None = None
        self._run_id: str | None = None
        self._worker: asyncio.Task[None] | None = None
        self._command_queue: asyncio.Queue[ClientCommandEnvelope] = asyncio.Queue()
        self._subscribers: dict[str, asyncio.Queue[ServerEventEnvelope]] = {}
        self._session_lock = asyncio.Lock()

    async def start(self) -> None:
        if self._worker is not None:
            return
        self._worker = asyncio.create_task(
            self.run_forever(),
            name=f"session-actor:{self.thread_id}",
        )

    async def close(self) -> None:
        worker = self._worker
        self._worker = None
        if worker is not None:
            worker.cancel()
            try:
                await worker
            except asyncio.CancelledError:
                pass

        if self._session is not None:
            await self._session.close()
            self._session = None

        self._subscribers.clear()

    async def enqueue(self, command: ClientCommandEnvelope) -> None:
        await self.start()
        await self._command_queue.put(command)

    async def attach(
        self,
        *,
        last_seen_seq: int | None = None,
        max_queue_size: int | None = None,
        checkpoint_id: str | None = None,
    ) -> SessionSubscription:
        del last_seen_seq
        await self.start()
        await self.configure(checkpoint_id=checkpoint_id)
        queue: asyncio.Queue[ServerEventEnvelope] = asyncio.Queue(
            maxsize=max_queue_size or self.subscriber_queue_size
        )
        subscriber_id = uuid4().hex
        self._subscribers[subscriber_id] = queue

        snapshot = await self.snapshot()
        await self._push_event(
            queue,
            self._make_event(
                event_type="session.snapshot",
                payload=SessionSnapshotPayload(phase=snapshot, run_id=self._run_id),
                seq=self._seq,
            ),
        )
        return SessionSubscription(
            thread_id=self.thread_id,
            subscriber_id=subscriber_id,
            queue=queue,
            _close_callback=self.detach,
        )

    async def detach(self, subscriber_id: str) -> None:
        self._subscribers.pop(subscriber_id, None)

    async def configure(self, *, checkpoint_id: str | None = None) -> None:
        if checkpoint_id is None:
            return
        if self._session is not None and checkpoint_id != self.checkpoint_id:
            raise RuntimeError("checkpoint_id cannot change after the session is open.")
        self.checkpoint_id = checkpoint_id

    async def snapshot(self, *, checkpoint_id: str | None = None) -> SessionPhase:
        await self.configure(checkpoint_id=checkpoint_id)
        session = await self._ensure_session()
        self._phase = await session.refresh_phase()
        return self._phase

    async def models_banner(self, *, checkpoint_id: str | None = None) -> str:
        await self.configure(checkpoint_id=checkpoint_id)
        session = await self._ensure_session()
        return session.models_banner

    async def list_checkpoint_history(
        self,
        *,
        checkpoint_id: str | None = None,
    ) -> AsyncIterator[Any]:
        await self.configure(checkpoint_id=checkpoint_id)
        session = await self._ensure_session()
        async for state in session.list_checkpoint_history():
            yield state

    async def emit(
        self,
        event_type: GatewayEventType | str,
        payload: BaseModel | dict[str, Any],
    ) -> ServerEventEnvelope:
        self._seq += 1
        event = self._make_event(event_type=event_type, payload=payload, seq=self._seq)
        await self._fan_out(event)
        return event

    async def run_forever(self) -> None:
        while True:
            command = await self._command_queue.get()
            try:
                await self._handle_command(command)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._handle_failure(
                    run_id=self._run_id or f"run_{uuid4().hex}",
                    command=command,
                    exc=exc,
                )
            finally:
                self._command_queue.task_done()

    async def _handle_command(self, command: ClientCommandEnvelope) -> None:
        if command.type == "session.create":
            payload = SessionCreatePayload.model_validate(command.payload)
            await self.configure(checkpoint_id=payload.checkpoint_id)
            await self._ensure_session()
            await self._emit_snapshot()
            return

        if command.type == "session.attach":
            payload = SessionAttachPayload.model_validate(command.payload)
            await self.configure(checkpoint_id=payload.checkpoint_id)
            await self._ensure_session()
            await self._emit_snapshot()
            return

        if command.type == "session.resume":
            await self._execute_run(
                command=command,
                starter=lambda session, on_event=None: session.resume(on_event=on_event),
            )
            return

        if command.type == "ping":
            payload = PingPayload.model_validate(command.payload)
            await self.emit("pong", PongPayload(nonce=payload.nonce))
            return

        if command.type == "user.feedback":
            payload = UserFeedbackPayload.model_validate(command.payload)
            session = await self._ensure_session()
            await session.add_feedback(payload.text)
            await self._emit_snapshot()
            return

        if command.type == "user.message":
            payload = UserMessagePayload.model_validate(command.payload)
            await self._execute_run(
                command=command,
                starter=lambda session, on_event=None: session.submit_user_message(
                    payload.text,
                    on_event=on_event,
                ),
            )
            return

        if command.type == "user.answer":
            payload = UserAnswerPayload.model_validate(command.payload)
            await self._execute_run(
                command=command,
                starter=lambda session, on_event=None: session.answer_user(
                    payload.text,
                    on_event=on_event,
                ),
            )
            return

        await self.emit(
            "error",
            ErrorPayload(
                code="unsupported_command",
                message=f"Unsupported gateway command: {command.type}",
                details={"command_id": command.id},
            ),
        )

    async def _execute_run(
        self,
        *,
        command: ClientCommandEnvelope,
        starter: Callable[[AgentSession, Callable[[], Awaitable[None]] | None], Awaitable[SessionPhase]],
    ) -> None:
        run_id = f"run_{uuid4().hex}"
        self._run_id = run_id
        await self.emit(
            "run.started",
            RunStartedPayload(
                run_id=run_id,
                command_id=command.id,
                command_type=command.type,
            ),
        )

        try:
            phase = await self._run_until_blocked(starter, run_id=run_id)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._handle_failure(run_id=run_id, command=command, exc=exc)
            return

        self._phase = phase
        if phase.status == "completed":
            await self.emit("run.completed", RunCompletedPayload(run_id=run_id, phase=phase))
        await self._emit_snapshot(run_id=run_id)

    async def _run_until_blocked(
        self,
        starter: Callable[[AgentSession, Callable[[], Awaitable[None]] | None], Awaitable[SessionPhase]],
        *,
        run_id: str,
    ) -> SessionPhase:
        session = await self._ensure_session()

        async def on_progress() -> None:
            phase = await session.refresh_phase()
            self._phase = phase
            if phase.status != "completed":
                await self.emit(
                    "run.progress",
                    RunProgressPayload(run_id=run_id, status=phase.status),
                )

        phase = await starter(session, on_event=on_progress)
        while phase.status == "resumable":
            phase = await session.resume(on_event=on_progress)
        return phase

    async def _handle_failure(
        self,
        *,
        run_id: str,
        command: ClientCommandEnvelope,
        exc: Exception,
    ) -> None:
        self._phase = SessionPhase(
            thread_id=self.thread_id,
            status="failed",
            message_latest_idx=self._phase.message_latest_idx,
        )
        error = ErrorPayload(
            code="run_failed",
            message=str(exc),
            details={
                "command_id": command.id,
                "command_type": command.type,
            },
        )
        await self.emit(
            "run.failed",
            RunFailedPayload(run_id=run_id, error=error, phase=self._phase),
        )
        await self._emit_snapshot(run_id=run_id)

    async def _emit_snapshot(self, *, run_id: str | None = None) -> ServerEventEnvelope:
        return await self.emit(
            "session.snapshot",
            SessionSnapshotPayload(phase=self._phase, run_id=run_id or self._run_id),
        )

    async def _ensure_session(self) -> AgentSession:
        if self._session is not None:
            return self._session

        async with self._session_lock:
            if self._session is not None:
                return self._session

            self._session = await self.kernel.open_session(
                handler=GatewayHandler(self),
                options=SessionOpenOptions(
                    entrypoint=self.entrypoint,
                    thread_id=self.thread_id,
                    checkpoint_id=self.checkpoint_id,
                    callbacks=self.callbacks_factory(self.thread_id),
                ),
            )
            return self._session

    def _make_event(
        self,
        *,
        event_type: GatewayEventType | str,
        payload: BaseModel | dict[str, Any],
        seq: int | None,
    ) -> ServerEventEnvelope:
        if isinstance(payload, BaseModel):
            payload_dict = payload.model_dump()
        else:
            payload_dict = dict(payload)

        return ServerEventEnvelope(
            id=f"evt_{uuid4().hex}",
            type=event_type,
            thread_id=self.thread_id,
            seq=seq,
            payload=payload_dict,
        )

    async def _fan_out(self, event: ServerEventEnvelope) -> None:
        for queue in list(self._subscribers.values()):
            await self._push_event(queue, event)

    async def _push_event(
        self,
        queue: asyncio.Queue[ServerEventEnvelope],
        event: ServerEventEnvelope,
    ) -> None:
        if queue.full():
            try:
                queue.get_nowait()
            except asyncio.QueueEmpty:
                pass
        await queue.put(event)


class SessionManager:
    """Gateway-facing facade used by CLI, TUI, web, or chat adapters."""

    def __init__(
        self,
        *,
        kernel: AgentKernel,
        entrypoint: str = "gateway",
        callbacks_factory: Callable[[str], list[Any]] | None = None,
        subscriber_queue_size: int = 100,
    ):
        self.kernel = kernel
        self.entrypoint = entrypoint
        self.callbacks_factory = callbacks_factory or (lambda _thread_id: [])
        self.subscriber_queue_size = subscriber_queue_size
        self._actors: dict[str, SessionActor] = {}
        self._actors_lock = asyncio.Lock()

    async def start(self) -> None:
        await self.kernel.start()

    async def close(self) -> None:
        actors = list(self._actors.values())
        self._actors.clear()
        for actor in actors:
            await actor.close()
        await self.kernel.close()

    async def dispatch(self, command: ClientCommandEnvelope) -> None:
        actor = await self._get_or_create_actor(command.thread_id)
        await actor.enqueue(command)

    async def subscribe(
        self,
        thread_id: str,
        *,
        last_seen_seq: int | None = None,
        max_queue_size: int | None = None,
        checkpoint_id: str | None = None,
    ) -> SessionSubscription:
        actor = await self._get_or_create_actor(thread_id)
        return await actor.attach(
            last_seen_seq=last_seen_seq,
            max_queue_size=max_queue_size,
            checkpoint_id=checkpoint_id,
        )

    async def snapshot(self, thread_id: str, *, checkpoint_id: str | None = None) -> SessionPhase:
        actor = await self._get_or_create_actor(thread_id)
        return await actor.snapshot(checkpoint_id=checkpoint_id)

    async def models_banner(self, thread_id: str, *, checkpoint_id: str | None = None) -> str:
        actor = await self._get_or_create_actor(thread_id)
        return await actor.models_banner(checkpoint_id=checkpoint_id)

    async def list_checkpoint_history(
        self,
        thread_id: str,
        *,
        checkpoint_id: str | None = None,
    ) -> AsyncIterator[Any]:
        actor = await self._get_or_create_actor(thread_id)
        async for state in actor.list_checkpoint_history(checkpoint_id=checkpoint_id):
            yield state

    async def _get_or_create_actor(self, thread_id: str) -> SessionActor:
        async with self._actors_lock:
            actor = self._actors.get(thread_id)
            if actor is None:
                actor = SessionActor(
                    kernel=self.kernel,
                    thread_id=thread_id,
                    entrypoint=self.entrypoint,
                    callbacks_factory=self.callbacks_factory,
                    subscriber_queue_size=self.subscriber_queue_size,
                )
                self._actors[thread_id] = actor

        await actor.start()
        return actor
