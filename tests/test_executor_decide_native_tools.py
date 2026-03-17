import sys
from pathlib import Path

import pytest
from langchain_core.callbacks import CallbackManagerForLLMRun
from langchain_core.language_models import BaseChatModel
from langchain_core.messages import AIMessage, BaseMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from pydantic import Field

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_tools.base import BaseTool
from agent_tools.registry import ToolRegistry
from event_stream_store import global_stream_manager
from graph_nodes.executor_node import ExecutorDecideNode


class NativeToolDummyModel(BaseChatModel):
    queued_tool_calls: list[dict] = Field(default_factory=list)
    captured_tools: list | None = None
    captured_tool_choice: str | None = None

    @property
    def _llm_type(self) -> str:
        return "native-tool-dummy"

    @property
    def _identifying_params(self):
        return {}

    def get_num_tokens(self, text: str) -> int:
        return len(text)

    def _generate(
        self,
        messages: list[BaseMessage],
        stop=None,
        run_manager: CallbackManagerForLLMRun | None = None,
        **kwargs,
    ) -> ChatResult:
        return ChatResult(
            generations=[
                ChatGeneration(
                    message=AIMessage(content="", tool_calls=self.queued_tool_calls)
                )
            ]
        )

    def bind_tools(self, tools, *, tool_choice=None, **kwargs):
        object.__setattr__(self, "captured_tools", list(tools))
        object.__setattr__(self, "captured_tool_choice", tool_choice)
        return self


class NoopCompressor:
    async def compress(self, stream, thread_id, logger=None):
        return False


class EchoTool(BaseTool):
    name = "echo"
    description = "Echo the provided text."
    parameters_schema = {
        "type": "object",
        "properties": {
            "text": {"type": "string"},
        },
        "required": ["text"],
    }

    async def execute(self, **kwargs):
        return kwargs["text"]


@pytest.mark.asyncio
async def test_executor_decide_uses_native_tool_call(tmp_path):
    global_stream_manager.db_path = str(tmp_path / "executor_decide.db")
    global_stream_manager._streams = {}
    await global_stream_manager.init_db()

    model = NativeToolDummyModel(
        queued_tool_calls=[{"name": "echo", "args": {"text": "hello"}, "id": "call-1"}]
    )
    registry = ToolRegistry()
    registry.register(EchoTool())

    node = ExecutorDecideNode(model=model, compressor=NoopCompressor(), tool_registry=registry)
    result = await node(
        {
            "message_latest_idx": 0,
            "current_step": "1",
            "plan_steps": [
                {
                    "id": "1",
                    "title": "Echo a message",
                    "objective": "Call the echo tool.",
                    "done_when": ["The echo tool has been called."],
                    "status": "in_progress",
                }
            ],
            "progress_summary": "",
            "replan_reason": "",
        },
        {"configurable": {"thread_id": "thread-1"}},
    )

    assert model.captured_tool_choice is None
    assert all(tool["function"]["name"] != "mark_step_complete" for tool in model.captured_tools)
    assert result["is_step_completed"] is False
    assert result["tool_call"].name == "echo"
    assert result["tool_call"].parameters == {"text": "hello"}


@pytest.mark.asyncio
async def test_executor_decide_marks_step_complete_when_no_tool_is_called(tmp_path):
    global_stream_manager.db_path = str(tmp_path / "executor_decide_complete.db")
    global_stream_manager._streams = {}
    await global_stream_manager.init_db()

    model = NativeToolDummyModel(queued_tool_calls=[])
    registry = ToolRegistry()
    registry.register(EchoTool())

    node = ExecutorDecideNode(model=model, compressor=NoopCompressor(), tool_registry=registry)
    result = await node(
        {
            "message_latest_idx": 0,
            "current_step": "1",
            "plan_steps": [
                {
                    "id": "1",
                    "title": "Echo a message",
                    "objective": "Call the echo tool.",
                    "done_when": ["The echo tool has been called."],
                    "status": "in_progress",
                }
            ],
            "progress_summary": "The active step's evidence is complete.",
            "replan_reason": "",
        },
        {"configurable": {"thread_id": "thread-1"}},
    )

    assert result == {"is_step_completed": True, "tool_call": None}
