from __future__ import annotations

from dataclasses import dataclass
from typing import Any, AsyncIterator, Awaitable, Callable

from langgraph.types import Command

from event_stream_store import global_stream_manager
from graph_nodes import global_feedback_manager
from model_providers import ResolvedModels

from .protocol import SessionPhase, UserPrompt


@dataclass
class AgentSession:
    app: Any
    connection: Any
    config: dict[str, Any]
    thread_id: str
    resolved_models: ResolvedModels

    async def close(self) -> None:
        await self.connection.close()

    @property
    def models_banner(self) -> str:
        return (
            "Using Models: "
            f"planner={self.resolved_models.planner_provider}/{self.resolved_models.planner_model} "
            f"(profile={self.resolved_models.planner_profile}), "
            f"executor={self.resolved_models.executor_provider}/{self.resolved_models.executor_model} "
            f"(profile={self.resolved_models.executor_profile})"
        )

    async def refresh_phase(self) -> SessionPhase:
        snapshot = await self.app.aget_state(self.config)
        return derive_session_phase(thread_id=self.thread_id, snapshot=snapshot)

    async def list_checkpoint_history(self) -> AsyncIterator[Any]:
        async for state in self.app.aget_state_history(self._base_config()):
            yield state

    async def add_feedback(self, text: str) -> None:
        await global_feedback_manager.add_feedback(self.thread_id, text)

    async def submit_user_message(
        self,
        text: str,
        on_event: Callable[[], Awaitable[None]] | None = None,
    ) -> SessionPhase:
        phase = await self.refresh_phase()
        stream = await global_stream_manager.sync_stream(self.thread_id, phase.message_latest_idx)
        current_idx = len(stream.get_all_event())
        await stream.add_message_event_async(text)
        current_idx += 1

        payload = {
            "user_query": text,
            "message_latest_idx": current_idx,
            "finished": False,
            "is_step_completed": False,
            "current_step": "0",
            "plan_steps": [],
            "progress_summary": "",
            "replan_reason": "",
        }
        return await self._run(payload, on_event=on_event)

    async def resume(self, on_event: Callable[[], Awaitable[None]] | None = None) -> SessionPhase:
        return await self._run(None, on_event=on_event)

    async def answer_user(
        self,
        text: str,
        on_event: Callable[[], Awaitable[None]] | None = None,
    ) -> SessionPhase:
        return await self._run(Command(resume=text), on_event=on_event)

    async def _run(
        self,
        input_value: dict[str, Any] | Command | None,
        on_event: Callable[[], Awaitable[None]] | None = None,
    ) -> SessionPhase:
        async for _event in self.app.astream(input_value, config=self.config):
            if on_event is not None:
                await on_event()

        self.config.get("configurable", {}).pop("checkpoint_id", None)
        return await self.refresh_phase()

    def _base_config(self) -> dict[str, Any]:
        configurable = dict(self.config.get("configurable", {}))
        configurable.pop("checkpoint_id", None)
        return {
            "configurable": configurable,
            "callbacks": self.config.get("callbacks", []),
        }


def derive_session_phase(thread_id: str, snapshot: Any) -> SessionPhase:
    values = getattr(snapshot, "values", None) or {}
    message_latest_idx = int(values.get("message_latest_idx", 0))
    snapshot_next = getattr(snapshot, "next", None)

    if not values:
        return SessionPhase(
            thread_id=thread_id,
            status="needs_input",
            message_latest_idx=0,
        )

    interrupt_value = _extract_interrupt_value(snapshot)
    if interrupt_value and interrupt_value.get("type") == "ask_user":
        return SessionPhase(
            thread_id=thread_id,
            status="waiting_user",
            message_latest_idx=message_latest_idx,
            question=UserPrompt(
                text=str(interrupt_value.get("content", "")),
                attachments=interrupt_value.get("attachments"),
            ),
        )

    if snapshot_next:
        return SessionPhase(
            thread_id=thread_id,
            status="resumable",
            message_latest_idx=message_latest_idx,
        )

    return SessionPhase(
        thread_id=thread_id,
        status="completed",
        message_latest_idx=message_latest_idx,
    )


def _extract_interrupt_value(snapshot: Any) -> dict[str, Any] | None:
    tasks = getattr(snapshot, "tasks", None) or []
    if not tasks:
        return None

    interrupts = getattr(tasks[0], "interrupts", None) or []
    if not interrupts:
        return None

    value = getattr(interrupts[-1], "value", None)
    if isinstance(value, dict):
        return value
    return None
