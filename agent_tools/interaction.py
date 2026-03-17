from typing import Optional, List, Union
from .base import BaseTool, ToolResult
from interaction_handlers import UserInteractionHandler

class NotifyUserTool(BaseTool):
    def __init__(self, handler: UserInteractionHandler):
        self.name = "message_notify_user"
        self.description = "Send a message to user without requiring a response. Use for acknowledging receipt of messages, providing progress updates, reporting task completion, or explaining changes in approach."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Message text to display to user"
                },
                "attachments": {
                    "anyOf": [
                        {"type": "string"},
                        {"items": {"type": "string"}, "type": "array"}
                    ],
                    "description": "(Optional) List of attachments to show to user, can be file paths or URLs"
                }
            },
            "required": ["text"]
        }
        self.handler = handler

    async def execute(self, text: str, attachments: Optional[Union[str, List[str]]] = None) -> ToolResult:
        await self.handler.notify_user(text=text, attachments=attachments)
        return ToolResult.text(f"Notify Successfully with following content:\n{text}")

class AskUserTool(BaseTool):
    def __init__(self, handler: UserInteractionHandler):
        self.name = "message_ask_user"
        self.description = "Ask user a question and wait for response. Use for requesting clarification, asking for confirmation, or gathering additional information."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "text": {
                    "type": "string",
                    "description": "Question text to present to user"
                },
                "attachments": {
                    "anyOf": [
                        {"type": "string"},
                        {"items": {"type": "string"}, "type": "array"}
                    ],
                    "description": "(Optional) List of question-related files or reference materials"
                }
            },
            "required": ["text"]
        }
        self.handler = handler

    async def execute(self, text: str, attachments: Optional[Union[str, List[str]]] = None) -> ToolResult:
        result = await self.handler.ask_user(text=text, attachments=attachments)
        return ToolResult.text(result)
