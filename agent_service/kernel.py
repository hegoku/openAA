from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import aiosqlite

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.checkpoint.serde.jsonplus import JsonPlusSerializer

from agent_runtimes import LocalRuntime
from agent_tools.backends.local_backend import LocalFileSystemBackend
from agent_tools.backends.tavily_backend import TavilyBackend
from agent_tools.filesystem import (
    FileFindByNameTool,
    FileFindInContentTool,
    FileReadTool,
    FileStrReplaceTool,
    FileWriteTool,
)
from agent_tools.interaction import AskUserTool, NotifyUserTool
from agent_tools.mcp import MCPCallTool
from agent_tools.misc import IdleTool
from agent_tools.registry import ToolRegistry
from agent_tools.shell import ShellExecTool
from agent_tools.skill import SkillLoadTool
from agent_tools.web import WebFetchTool, WebSearchTool
from event_stream_store import global_stream_manager
from graph_nodes import build_agent_graph
from interaction_handlers import UserInteractionHandler
from mcp_manager import MCPManager
from model_providers import ModelProviderManager, ResolvedModels
from skills import SkillManager

from .session import AgentSession


CHECKPOINT_MSGPACK_ALLOWLIST = (
    ("schemas", "ExecutorToolCallOutput"),
)


def build_checkpoint_serializer() -> JsonPlusSerializer:
    return JsonPlusSerializer(allowed_msgpack_modules=CHECKPOINT_MSGPACK_ALLOWLIST)


@dataclass(frozen=True)
class KernelSettings:
    providers_config: str = "providers.json"
    provider: str | None = None
    model: str | None = None
    model_profile: str | None = None
    db_path: str = "agent_state.db"
    workspace_dir: str = "./workspace"


@dataclass(frozen=True)
class SessionOpenOptions:
    entrypoint: str
    thread_id: str
    checkpoint_id: str | None = None
    callbacks: list[Any] = field(default_factory=list)


class AgentKernel:
    def __init__(self, settings: KernelSettings):
        self.settings = settings
        self.provider_manager = ModelProviderManager.from_file(settings.providers_config)
        self.web_backend = TavilyBackend()
        self.file_backend = LocalFileSystemBackend(settings.workspace_dir, strict_read=False)
        self.runtime = LocalRuntime(settings.workspace_dir)

        self._mcp_manager: MCPManager | None = None
        self._skill_manager: SkillManager | None = None
        self._started = False

    @property
    def runtime_name(self) -> str:
        return self.runtime.__class__.__name__

    async def start(self) -> None:
        if self._started:
            return

        await global_stream_manager.init_db()

        self._mcp_manager = MCPManager()
        await self._mcp_manager.initialize()
        self._skill_manager = SkillManager()
        self._started = True

    async def close(self) -> None:
        if not self._started:
            return

        if self._mcp_manager is not None:
            await self._mcp_manager.cleanup()

        self._started = False

    async def open_session(
        self,
        *,
        handler: UserInteractionHandler,
        options: SessionOpenOptions,
    ) -> AgentSession:
        if not self._started or self._mcp_manager is None or self._skill_manager is None:
            raise RuntimeError("AgentKernel.start() must be called before opening a session.")

        resolved_models = self.provider_manager.create_models(
            entrypoint=options.entrypoint,
            profile_override=self.settings.model_profile,
            provider_override=self.settings.provider,
            model_override=self.settings.model,
        )

        conn = await aiosqlite.connect(self.settings.db_path, timeout=30)
        await conn.execute("PRAGMA journal_mode=WAL;")
        checkpointer = AsyncSqliteSaver(conn, serde=build_checkpoint_serializer())

        tool_registry = self._build_tool_registry(handler=handler)
        app = build_agent_graph(
            planner_model=resolved_models.planner,
            executor_model=resolved_models.executor,
            runtime=self.runtime,
            checkpointer=checkpointer,
            skill_manager=self._skill_manager,
            mcp_manager=self._mcp_manager,
            tool_registry=tool_registry,
        )

        config = {
            "configurable": {"thread_id": options.thread_id},
            "callbacks": list(options.callbacks),
        }
        if options.checkpoint_id:
            config["configurable"]["checkpoint_id"] = options.checkpoint_id

        return AgentSession(
            app=app,
            connection=conn,
            config=config,
            thread_id=options.thread_id,
            resolved_models=resolved_models,
        )

    def _build_tool_registry(self, *, handler: UserInteractionHandler) -> ToolRegistry:
        if self._mcp_manager is None or self._skill_manager is None:
            raise RuntimeError("AgentKernel.start() must be called before building tools.")

        registry = ToolRegistry()

        registry.register(FileReadTool(self.file_backend))
        registry.register(FileWriteTool(self.file_backend))
        registry.register(FileStrReplaceTool(self.file_backend))
        registry.register(FileFindInContentTool(self.file_backend))
        registry.register(FileFindByNameTool(self.file_backend))

        registry.register(ShellExecTool(self.file_backend))

        registry.register(WebSearchTool(self.web_backend))
        registry.register(WebFetchTool(self.web_backend))

        registry.register(NotifyUserTool(handler))
        registry.register(AskUserTool(handler))

        registry.register(SkillLoadTool(self._skill_manager))
        registry.register(MCPCallTool(self._mcp_manager))
        registry.register(IdleTool())
        return registry


def format_resolved_models(resolved_models: ResolvedModels) -> str:
    return (
        "Using Models: "
        f"planner={resolved_models.planner_provider}/{resolved_models.planner_model} "
        f"(profile={resolved_models.planner_profile}), "
        f"executor={resolved_models.executor_provider}/{resolved_models.executor_model} "
        f"(profile={resolved_models.executor_profile})"
    )
