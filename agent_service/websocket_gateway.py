from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ValidationError
from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

from .gateway import SessionManager, SessionSubscription
from .protocol import (
    ClientCommandEnvelope,
    ErrorPayload,
    PingPayload,
    PongPayload,
    ServerEventEnvelope,
    SessionAttachPayload,
    SessionCreatePayload,
)


@dataclass
class _ConnectionState:
    websocket: ServerConnection
    manager: SessionManager
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    subscriptions: dict[str, SessionSubscription] = field(default_factory=dict)
    tasks: dict[str, asyncio.Task[None]] = field(default_factory=dict)
    _closed: bool = False

    async def run(self) -> None:
        try:
            while True:
                raw_message = await self.websocket.recv()
                await self._handle_raw_message(raw_message)
        except ConnectionClosed:
            return
        finally:
            await self.close()

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        tasks = list(self.tasks.values())
        self.tasks.clear()
        for task in tasks:
            task.cancel()
        for task in tasks:
            try:
                await task
            except asyncio.CancelledError:
                pass

        subscriptions = list(self.subscriptions.values())
        self.subscriptions.clear()
        for subscription in subscriptions:
            await subscription.close()

    async def _handle_raw_message(self, raw_message: str | bytes) -> None:
        if isinstance(raw_message, bytes):
            try:
                raw_message = raw_message.decode("utf-8")
            except UnicodeDecodeError:
                await self._send_error(
                    code="invalid_encoding",
                    message="WebSocket commands must be UTF-8 JSON text.",
                )
                return

        try:
            payload = json.loads(raw_message)
        except json.JSONDecodeError as exc:
            await self._send_error(
                code="invalid_json",
                message=f"Invalid JSON payload: {exc.msg}",
            )
            return

        try:
            command = ClientCommandEnvelope.model_validate(payload)
        except ValidationError as exc:
            thread_id = payload.get("thread_id", "") if isinstance(payload, dict) else ""
            await self._send_error(
                code="invalid_command",
                message="Invalid client command envelope.",
                thread_id=thread_id,
                details={"errors": exc.errors()},
            )
            return

        try:
            await self._handle_command(command)
        except ValidationError as exc:
            await self._send_error(
                code="invalid_command_payload",
                message=f"Invalid payload for command {command.type}.",
                thread_id=command.thread_id,
                details={"errors": exc.errors()},
            )

    async def _handle_command(self, command: ClientCommandEnvelope) -> None:
        if command.type == "ping":
            payload = PingPayload.model_validate(command.payload)
            await self._send_event(
                self._build_event(
                    event_type="pong",
                    thread_id=command.thread_id,
                    payload=PongPayload(nonce=payload.nonce),
                )
            )
            return

        created = await self._ensure_subscription(command)
        if command.type in {"session.create", "session.attach"} and created:
            return

        await self.manager.dispatch(command)

    async def _ensure_subscription(self, command: ClientCommandEnvelope) -> bool:
        if command.thread_id in self.subscriptions:
            return False

        checkpoint_id: str | None = None
        last_seen_seq: int | None = None

        if command.type == "session.create":
            payload = SessionCreatePayload.model_validate(command.payload)
            checkpoint_id = payload.checkpoint_id
        elif command.type == "session.attach":
            payload = SessionAttachPayload.model_validate(command.payload)
            checkpoint_id = payload.checkpoint_id
            last_seen_seq = payload.last_seen_seq

        subscription = await self.manager.subscribe(
            command.thread_id,
            checkpoint_id=checkpoint_id,
            last_seen_seq=last_seen_seq,
        )
        self.subscriptions[command.thread_id] = subscription
        self.tasks[command.thread_id] = asyncio.create_task(
            self._forward_subscription(command.thread_id, subscription),
            name=f"websocket-subscription:{command.thread_id}",
        )
        return True

    async def _forward_subscription(
        self,
        thread_id: str,
        subscription: SessionSubscription,
    ) -> None:
        try:
            while True:
                event = await subscription.get()
                await self._send_event(event)
        except ConnectionClosed:
            return
        except asyncio.CancelledError:
            raise
        finally:
            self.tasks.pop(thread_id, None)
            self.subscriptions.pop(thread_id, None)
            await subscription.close()

    async def _send_error(
        self,
        *,
        code: str,
        message: str,
        thread_id: str = "",
        details: dict[str, Any] | None = None,
    ) -> None:
        await self._send_event(
            self._build_event(
                event_type="error",
                thread_id=thread_id,
                payload=ErrorPayload(
                    code=code,
                    message=message,
                    details=details or {},
                ),
            )
        )

    async def _send_event(self, event: ServerEventEnvelope) -> None:
        async with self.send_lock:
            await self.websocket.send(event.model_dump_json())

    def _build_event(
        self,
        *,
        event_type: str,
        thread_id: str,
        payload: BaseModel | dict[str, Any],
    ) -> ServerEventEnvelope:
        if isinstance(payload, BaseModel):
            payload_dict = payload.model_dump()
        else:
            payload_dict = dict(payload)

        return ServerEventEnvelope(
            id=f"evt_{uuid4().hex}",
            type=event_type,
            thread_id=thread_id,
            seq=None,
            payload=payload_dict,
        )


class WebSocketGateway:
    """WebSocket transport adapter over the shared session gateway."""

    def __init__(
        self,
        *,
        manager: SessionManager,
        host: str = "127.0.0.1",
        port: int = 8765,
        max_size: int = 1_048_576,
    ):
        self.manager = manager
        self.host = host
        self.port = port
        self.max_size = max_size
        self._server: Server | None = None

    @property
    def bound_port(self) -> int:
        if self._server is None or not self._server.sockets:
            raise RuntimeError("WebSocketGateway has not started yet.")
        return int(self._server.sockets[0].getsockname()[1])

    async def start(self) -> None:
        if self._server is not None:
            return

        await self.manager.start()
        self._server = await serve(
            self._handle_connection,
            self.host,
            self.port,
            max_size=self.max_size,
        )

    async def close(self) -> None:
        server = self._server
        self._server = None
        if server is not None:
            server.close()
            await server.wait_closed()

        await self.manager.close()

    async def serve_forever(self) -> None:
        await self.start()
        assert self._server is not None
        await self._server.serve_forever()

    async def _handle_connection(self, websocket: ServerConnection) -> None:
        state = _ConnectionState(websocket=websocket, manager=self.manager)
        await state.run()
