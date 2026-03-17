from typing import Dict, List, Optional, Any
from .base import BaseTool

class ToolRegistry:
    """
    Central registry for all tools available to the agent.
    Manages tool registration, retrieval, and schema generation.
    """
    def __init__(self):
        self._tools: Dict[str, BaseTool] = {}

    def register(self, tool: BaseTool):
        """
        Register a tool instance.
        If a tool with the same name exists, it will be overwritten.
        """
        if tool.name in self._tools:
            print(f"Warning: Overwriting existing tool '{tool.name}'")
        self._tools[tool.name] = tool

    def get_tool(self, name: str) -> Optional[BaseTool]:
        """Retrieve a tool by its name."""
        return self._tools.get(name)

    def list_tools(self) -> List[BaseTool]:
        """Return a list of all registered tools."""
        return list(self._tools.values())

    def get_tools_json(self) -> List[Dict[str, Any]]:
        """
        Generate the JSON schema for all registered tools, compatible with LLM function calling.
        """
        return [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters_schema
                }
            }
            for tool in self._tools.values()
        ]

    def get_tools_summary(self) -> List[Dict[str, str]]:
        """
        Return a slim capability summary for planning.
        This is intentionally not executable tool-calling schema.
        """
        return [
            {
                "name": tool.name,
                "description": tool.description,
            }
            for tool in self._tools.values()
        ]
