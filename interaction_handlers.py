from abc import ABC, abstractmethod
from typing import Any, Optional, Union, List
import asyncio
from langgraph.types import interrupt

class TerminalColors:
    DARK_WHITE = '\033[37m'
    BRIGHT_BLACK = '\033[90m'
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    BRIGHT_MAGENTA = '\033[95m'
    CYAN = '\033[96m'
    WHITE = '\033[97m'
    ENDC = '\033[0m'
    BOLD = '\033[1m'

class UserInteractionHandler(ABC):
    @abstractmethod
    async def ask_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None) -> str:
        pass

    @abstractmethod
    async def notify_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None):
        pass

class TerminalHandler(UserInteractionHandler):
    async def ask_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None) -> str:
        return interrupt({
            "type": "ask_user",
            "content": text,
            "attachments": attachments,
            "mode": "terminal"
        })

    async def notify_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None):
        print(f"\n{TerminalColors.WHITE}[Agent Notify]: {text}{TerminalColors.ENDC}")
        print(f"\n{TerminalColors.WHITE}[Attachments]: {attachments}{TerminalColors.ENDC}")

class WebHandler(UserInteractionHandler):
    def __init__(self, notification_queue: asyncio.Queue):
        self.notification_queue = notification_queue

    async def ask_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None) -> str:
        return interrupt({
            "type": "ask_user",
            "content": text,
            "attachments": attachments,
            "mode": "web"
        })

    async def notify_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None):
        await self.notification_queue.put({
            "type": "notify",
            "content": text,
            "attachments": attachments
        })

class TUIHandler(UserInteractionHandler):
    """
    Interaction handler designed specifically for the Textual TUI.
    It bridges agent prompts and notifications into the TUI.
    """
    def __init__(self, app_instance):
        """
        :param app_instance: The AgentTUI instance used to trigger UI updates
        """
        self.app = app_instance

    async def ask_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None) -> str:
        """
        Display a question in the UI and trigger a LangGraph interrupt
        to wait for user input.
        """
        # Trigger an interrupt.
        # The graph pauses here, and the TUI loop captures the paused state.
        # When the user submits input, Command(resume=input) returns that value here.
        return interrupt({
            "type": "ask_user",
            "content": text,
            "attachments": attachments,
            "mode": "tui"
        })

    async def notify_user(self, text: str, attachments: Optional[Union[str, List[str]]] = None):
        """
        Display a notification in the UI without interrupting execution.
        """
        self.app.call_from_thread(
            self.app.add_chat_message,
            content=text,
            is_user=False
        )
        
        if attachments:
            self.app.call_from_thread(
                self.app.add_system_log,
                f"📎 Attachments: {attachments}"
            )
