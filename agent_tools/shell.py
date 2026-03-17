from typing import Any
import inspect
from .base import BaseTool, ToolResult
from .interfaces import ShellBackend

class ShellExecTool(BaseTool):
    def __init__(self, backend: ShellBackend):
        self.name = "shell_exec"
        self.description = "Execute commands in a specified shell session. Use for running code, installing packages, or managing files."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "id": {
                    "type": "string",
                    "description": "Unique identifier of the target shell session"
                },
                "exec_dir": {
                    "type": "string",
                    "description": "Working directory for command execution (must use absolute path)"
                },
                "command": {
                    "type": "string",
                    "description": "Shell command to execute"
                }
            },
            "required": ["id", "exec_dir", "command"]
        }
        self.backend = backend

    async def execute(self, id: str, exec_dir: str, command: str) -> ToolResult:
        result = self.backend.shell_exec(id, exec_dir, command)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(str(result))
