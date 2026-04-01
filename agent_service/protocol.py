from __future__ import annotations

from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, Field, field_validator


GatewayCommandType: TypeAlias = Literal[
    "session.create",
    "session.attach",
    "session.resume",
    "user.message",
    "user.answer",
    "user.feedback",
    "session.pause",
    "session.cancel",
    "ping",
]

GatewayEventType: TypeAlias = Literal[
    "session.snapshot",
    "run.started",
    "run.progress",
    "agent.message",
    "agent.ask_user",
    "run.completed",
    "run.failed",
    "error",
    "pong",
]

SessionStatus: TypeAlias = Literal[
    "needs_input",
    "resumable",
    "waiting_user",
    "completed",
    "failed",
]


def normalize_attachments(attachments: str | list[str] | None) -> list[str]:
    if attachments is None:
        return []
    if isinstance(attachments, str):
        return [attachments]
    return list(attachments)


class Envelope(BaseModel):
    v: int = 1
    id: str
    type: str
    thread_id: str
    seq: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ClientCommandEnvelope(Envelope):
    type: GatewayCommandType | str


class ServerEventEnvelope(Envelope):
    type: GatewayEventType | str


class TextPayload(BaseModel):
    text: str
    attachments: list[str] = Field(default_factory=list)

    @field_validator("attachments", mode="before")
    @classmethod
    def _normalize_attachments(cls, value: str | list[str] | None) -> list[str]:
        return normalize_attachments(value)


class UserMessagePayload(TextPayload):
    pass


class UserAnswerPayload(TextPayload):
    pass


class UserFeedbackPayload(BaseModel):
    text: str


class SessionCreatePayload(BaseModel):
    checkpoint_id: str | None = None


class SessionAttachPayload(BaseModel):
    last_seen_seq: int | None = None
    checkpoint_id: str | None = None


class PingPayload(BaseModel):
    nonce: str | None = None


class PongPayload(BaseModel):
    nonce: str | None = None


class UserPrompt(BaseModel):
    kind: Literal["ask_user"] = "ask_user"
    text: str
    attachments: list[str] = Field(default_factory=list)

    @field_validator("attachments", mode="before")
    @classmethod
    def _normalize_attachments(cls, value: str | list[str] | None) -> list[str]:
        return normalize_attachments(value)


class SessionPhase(BaseModel):
    thread_id: str
    status: SessionStatus
    message_latest_idx: int = 0
    question: UserPrompt | None = None


class SessionSnapshotPayload(BaseModel):
    phase: SessionPhase
    run_id: str | None = None


class RunStartedPayload(BaseModel):
    run_id: str
    command_id: str
    command_type: GatewayCommandType | str


class RunProgressPayload(BaseModel):
    run_id: str
    status: SessionStatus


class AgentMessagePayload(TextPayload):
    pass


class AgentAskUserPayload(BaseModel):
    prompt: UserPrompt


class RunCompletedPayload(BaseModel):
    run_id: str
    phase: SessionPhase


class ErrorPayload(BaseModel):
    code: str
    message: str
    details: dict[str, Any] = Field(default_factory=dict)


class RunFailedPayload(BaseModel):
    run_id: str
    error: ErrorPayload
    phase: SessionPhase | None = None
