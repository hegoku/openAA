import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_service.kernel import build_checkpoint_serializer
from schemas import ExecutorToolCallOutput


def test_checkpoint_serializer_round_trips_executor_tool_call_output():
    serde = build_checkpoint_serializer()

    encoded = serde.dumps_typed(
        {
            "tool_call": ExecutorToolCallOutput(
                name="echo",
                parameters={"text": "hello"},
            )
        }
    )

    decoded = serde.loads_typed(encoded)

    assert isinstance(decoded["tool_call"], ExecutorToolCallOutput)
    assert decoded["tool_call"] == ExecutorToolCallOutput(
        name="echo",
        parameters={"text": "hello"},
    )
