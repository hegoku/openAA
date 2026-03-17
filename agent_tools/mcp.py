from typing import Any, Dict, Optional
from .base import BaseTool, ToolResult
from mcp_manager import MCPManager

class MCPCallTool(BaseTool):
    def __init__(self, mcp_manager: MCPManager):
        self.name = "mcp_call"
        self.description = "Call a tool from an MCP server as listed in the 'MCP Source' Event."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "server_name": {
                    "type": "string",
                    "description": "The name of the MCP server hosting the tool."
                },
                "tool_name": {
                    "type": "string",
                    "description": "The name of the tool to call."
                },
                "arguments": {
                    "type": "object",
                    "description": "The arguments to pass to the tool, matching its schema."
                }
            },
            "required": ["server_name", "tool_name", "arguments"]
        }
        self.mcp_manager = mcp_manager

    async def execute(self, server_name: str, tool_name: str, arguments: Dict[str, Any]) -> ToolResult:
        try:
            result = await self.mcp_manager.execute_tool(server_name, tool_name, arguments)
            return ToolResult.text(str(result))
        except ValueError as e:
            return ToolResult.text(f"Error: {e}")
        except Exception as e:
            return ToolResult.text(f"Error executing MCP tool: {e}")
