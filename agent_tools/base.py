from abc import ABC, abstractmethod
from typing import Any, Dict, Optional, List, Union
from dataclasses import dataclass, field
from event_stream import Event

@dataclass
class ToolResult:
    """
    Encapsulates the result of a tool execution.
    Allows returning both text output (for LLM observation) and structured events.
    """
    output: str
    """Text content to be shown to the LLM as an Observation."""

    extra_events: List[Event] = field(default_factory=list)
    """Optional list of additional event objects to be added to the event stream."""

    skip_observation: bool = False
    """If True, the executor will NOT automatically generate an Observation event from 'output'."""

    stop_task: bool = False
    """If True, signals the executor that the task is finished (e.g., used by 'idle' tool)."""

    @classmethod
    def text(cls, content: str):
        """Helper to create a simple text result."""
        return cls(output=content)

class BaseTool(ABC):
    """
    Abstract base class for all tools.
    Separates tool definition (name, description, schema) from execution logic.
    """
    name: str
    description: str
    parameters_schema: Dict[str, Any]

    @abstractmethod
    async def execute(self, **kwargs) -> Union[str, ToolResult]:
        """
        Execute the tool's logic.

        Args:
            **kwargs: Arguments matching the parameters_schema.

        Returns:
            Union[str, ToolResult]:
            - If str: Treated as simple observation text.
            - If ToolResult: Full control over observation and extra events.
        """
        pass
