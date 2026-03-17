from .base import BaseTool, ToolResult

class IdleTool(BaseTool):
    def __init__(self):
        self.name = "idle"
        self.description = "A special tool to indicate you have completed all tasks and are about to enter idle state."
        self.parameters_schema = {
            "type": "object",
            "properties": {}
        }

    async def execute(self) -> ToolResult:
        return ToolResult(output="Task End", stop_task=True)
