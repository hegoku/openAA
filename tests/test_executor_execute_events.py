import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_tools.base import BaseTool
from agent_tools.registry import ToolRegistry
from event_stream import ActionEvent, CommonEvent, ObservationEvent
from event_stream_store import global_stream_manager
from graph_nodes.executor_node import ExecutorExecuteNode
from schemas import ExecutorToolCallOutput


class EchoTool(BaseTool):
    name = "echo"
    description = "Returns the provided text."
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
async def test_executor_execute_does_not_emit_executor_thought_event(tmp_path):
    global_stream_manager.db_path = str(tmp_path / "executor_events.db")
    global_stream_manager._streams = {}
    await global_stream_manager.init_db()

    registry = ToolRegistry()
    registry.register(EchoTool())
    node = ExecutorExecuteNode(tool_registry=registry)

    state = {
        "message_latest_idx": 0,
        "current_step": "1",
        "tool_call": ExecutorToolCallOutput(name="echo", parameters={"text": "hello"}),
    }
    config = {"configurable": {"thread_id": "thread-1"}}

    result = await node(state, config)
    stream = await global_stream_manager.load_stream("thread-1")
    events = stream.get_all_event()

    assert result["message_latest_idx"] == 2
    assert [type(event) for event in events] == [ActionEvent, ObservationEvent]
    assert not any(isinstance(event, CommonEvent) and event.type == "Executor Thought" for event in events)
    assert events[0].tool_name == "echo"
    assert events[1].content == "hello"
