from typing import Any, Dict
from .base import BaseTool, ToolResult
from mcp_manager import MCPManager

class MCPToolWrapper(BaseTool):
    """
    Adapter to expose any MCP tool as a native BaseTool.
    This allows individual MCP tools to be registered directly in the ToolRegistry.
    """
    def __init__(self, server_name: str, tool_name: str, tool_schema: Dict[str, Any], mcp_manager: MCPManager, name_prefix: str = ""):
        # Use provided name or default to {server_name}__{tool_name} to avoid conflicts
        self.name = f"{name_prefix}{tool_name}" if name_prefix else f"{server_name}__{tool_name}"

        self.description = tool_schema.get("description", "")
        # MCP schema structure matches our needs (inputSchema is the parameters)
        self.parameters_schema = tool_schema.get("inputSchema", {})

        self.server_name = server_name
        self.original_tool_name = tool_name
        self.mcp_manager = mcp_manager

    async def execute(self, **kwargs) -> ToolResult:
        try:
            result_text = await self.mcp_manager.execute_tool(
                self.server_name,
                self.original_tool_name,
                kwargs
            )
            return ToolResult.text(str(result_text))
        except ValueError as e:
            return ToolResult.text(f"Error: {e}")
        except Exception as e:
            return ToolResult.text(f"MCP Tool Error: {str(e)}")
