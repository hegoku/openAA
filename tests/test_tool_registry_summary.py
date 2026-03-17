import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_tools.base import BaseTool
from agent_tools.registry import ToolRegistry


class DummyTool(BaseTool):
    name = "dummy_tool"
    description = "A dummy tool used for planner capability summaries."
    parameters_schema = {
        "type": "object",
        "properties": {
            "value": {"type": "string"},
        },
        "required": ["value"],
    }

    async def execute(self, **kwargs):
        return kwargs["value"]


def test_tool_registry_returns_slim_summary():
    registry = ToolRegistry()
    registry.register(DummyTool())

    summary = registry.get_tools_summary()

    assert summary == [
        {
            "name": "dummy_tool",
            "description": "A dummy tool used for planner capability summaries.",
        }
    ]
