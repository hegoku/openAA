"""Shared kernel, session, gateway, and protocol helpers for agent entrypoints."""

from .gateway import GatewayHandler, SessionActor, SessionManager, SessionSubscription
from .kernel import AgentKernel, KernelSettings, SessionOpenOptions
from .protocol import ClientCommandEnvelope, ServerEventEnvelope, SessionPhase, UserPrompt
from .session import AgentSession, derive_session_phase
from .websocket_gateway import WebSocketGateway

__all__ = [
    "AgentKernel",
    "AgentSession",
    "ClientCommandEnvelope",
    "GatewayHandler",
    "KernelSettings",
    "ServerEventEnvelope",
    "SessionActor",
    "SessionManager",
    "SessionOpenOptions",
    "SessionPhase",
    "SessionSubscription",
    "UserPrompt",
    "WebSocketGateway",
    "derive_session_phase",
]
