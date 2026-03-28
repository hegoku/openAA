from typing import Any, Literal

from pydantic import BaseModel, Field


class Envelope(BaseModel):
    v: int = 1
    id: str
    type: str
    thread_id: str
    seq: int | None = None
    payload: dict[str, Any] = Field(default_factory=dict)


class ClientCommandEnvelope(Envelope):
    pass


class ServerEventEnvelope(Envelope):
    pass


class UserPrompt(BaseModel):
    kind: Literal["ask_user"] = "ask_user"
    text: str
    attachments: str | list[str] | None = None


class SessionPhase(BaseModel):
    thread_id: str
    status: Literal["needs_input", "resumable", "waiting_user", "completed"]
    message_latest_idx: int = 0
    question: UserPrompt | None = None
