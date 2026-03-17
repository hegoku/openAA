import asyncio
import os
import argparse
import aiosqlite
import signal
import threading  # Added for thread checking
import traceback
import time
from datetime import datetime
from dotenv import load_dotenv

# Textual Imports
from textual.app import App, ComposeResult
from textual.containers import VerticalScroll, Vertical, Container
from textual.widgets import Header, Footer, Input, Static, Label, LoadingIndicator, Log
from textual.screen import ModalScreen
from textual.binding import Binding
from textual import work
from textual.message import Message

# LangGraph & Core Imports
from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

# Agent Imports
from schemas import AgentState
from graph_nodes import build_agent_graph, global_feedback_manager
from event_stream_store import global_stream_manager

# TUI Components
from mcp_manager import MCPManager
from tui_components import TUILogger, ChatMessage, ToolLog, StepIndicator, ModelLog
from interaction_handlers import TUIHandler
from skills import SkillManager
from model_providers import ModelProviderManager

# Tool System Imports
from agent_tools.registry import ToolRegistry
from agent_tools.filesystem import FileReadTool, FileWriteTool, FileStrReplaceTool, FileFindInContentTool, FileFindByNameTool
from agent_tools.shell import ShellExecTool
from agent_tools.web import WebSearchTool, WebFetchTool
from agent_tools.interaction import NotifyUserTool, AskUserTool
from agent_tools.skill import SkillLoadTool
from agent_tools.mcp import MCPCallTool
from agent_tools.misc import IdleTool
from agent_tools.backends.local_backend import LocalFileSystemBackend
from agent_tools.backends.tavily_backend import TavilyBackend

# Runtime Imports
from agent_runtimes import LocalRuntime

load_dotenv()

DB_PATH = "agent_state.db"

class TracebackScreen(ModalScreen):
    """Screen to display exception traceback."""

    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self, tb_text: str):
        super().__init__()
        self.tb_text = tb_text

    def compose(self) -> ComposeResult:
        with Vertical(id="traceback_container"):
            yield Label("[bold red]An error occurred! Press ESC to close.[/]", classes="error_header")
            # Log widget is good for scrolling text
            log = Log(highlight=True, id="traceback_log")
            log.write(self.tb_text)
            yield log

    def on_mount(self):
        self.query_one(Log).write(self.tb_text)

    async def action_dismiss(self, result = None):
        self.dismiss(result)

class AgentTUI(App):
    """Jack Agent TUI Application"""

    CSS = """
    Screen {
        layout: grid;
        grid-size: 1 2;
        grid-rows: 1fr auto;
    }

    #history_container {
        height: 100%;
        overflow-y: auto;
        padding: 1;
        scrollbar-size: 1 1;
    }

    #input_area {
        dock: bottom;
        height: auto;
        background: $surface;
        padding: 1;
        border-top: solid $primary;
    }

    ChatMessage {
        margin-bottom: 1;
    }

    ToolLog {
        margin-bottom: 1;
    }

    ModelLog {
        margin-bottom: 1;
    }

    .system_log {
        color: $text-muted;
        text-style: italic;
        margin-left: 2;
    }

    #traceback_container {
        width: 80%;
        height: 80%;
        background: $surface;
        border: solid red;
        padding: 1;
        margin: 2;
        align: center middle;
    }

    .error_header {
        text-align: center;
        margin-bottom: 1;
    }
    """

    BINDINGS = [
        Binding("ctrl+c", "quit", "Quit"),
        Binding("ctrl+l", "clear_screen", "Clear History"),
        Binding("f12", "show_traceback", "Show Traceback"),
        Binding("escape", "handle_escape", "Pause/Resume"),
    ]

    def __init__(self, args):
        super().__init__()
        self.args = args
        self.agent_running = False
        self.thread_id = args.thread_id or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        self.app_inputs = asyncio.Queue() # Queue for user inputs from TUI to Agent
        self.agent_graph = None
        self.last_traceback = None
        self.last_esc_time = 0.0
        self.pause_event = asyncio.Event()
        self.pause_event.set()  # Start as running (not paused)

    def compose(self) -> ComposeResult:
        """Create child widgets for the app."""
        yield Header(show_clock=True)

        # History Container (Scrollable)
        with VerticalScroll(id="history_container"):
            # yield Static(f"🚀 Session started: {self.thread_id}", classes="system_log")
            yield Static("Initializing Agent Environment...", id="init_msg", classes="system_log")

        # Input Area
        with Container(id="input_area"):
            yield Input(placeholder="Type your instruction here (or 'exit' to quit)...", id="user_input")

        yield Footer()

    def on_mount(self):
        """Called when app starts."""
        self.title = "Jack Agent (TUI Mode)"
        # Automatically focus the input widget
        self.query_one("#user_input").focus()
        # Start the agent background worker
        self.run_agent_infrastructure()

    def call_from_thread(self, callback, *args, **kwargs):
        """
        Custom override to handle calls from async workers (which run in the main thread).
        Textual's default implementation raises RuntimeError if called from the main thread.
        This fix allows TUILogger and TUIHandler to work without modification.
        """
        if threading.current_thread() is threading.main_thread():
            # We are in the main thread (e.g. async worker), execute directly
            return callback(*args, **kwargs)
        else:
            # We are in a real separate thread, use Textual's mechanism
            return super().call_from_thread(callback, *args, **kwargs)

    async def on_input_submitted(self, message: Input.Submitted):
        """Handle user input submission."""
        user_text = message.value
        if not user_text:
            return

        # Check for quit command
        if user_text.strip().lower() in ("quit", "exit"):
            self.exit()
            return

        message.input.value = "" # Clear input

        # Display user message immediately
        # FIX: Removed 'await' because add_chat_message is synchronous
        self.add_chat_message(user_text, is_user=True)

        if self.agent_running:
            # If agent is running, this is FEEDBACK (Interrupt)
            await global_feedback_manager.add_feedback(self.thread_id, user_text)
            self.add_system_log(f"Feedback queued (will be processed at next step)...")
        else:
            # If agent is idle, this is a NEW COMMAND or RESUME
            await self.app_inputs.put(user_text)

    # --- UI Update Methods (Called from Worker) ---

    def add_chat_message(self, content: str, is_user: bool = False):
        history = self.query_one("#history_container")
        history.mount(ChatMessage(content, is_user))
        history.scroll_end(animate=False)

    def add_tool_log(self, name, inputs, outputs):
        history = self.query_one("#history_container")
        history.mount(ToolLog(name, inputs, outputs))
        history.scroll_end(animate=False)

    def add_model_log(self, node_name, raw_output, parsed_output):
        history = self.query_one("#history_container")
        history.mount(ModelLog(node_name, raw_output, parsed_output))
        history.scroll_end(animate=False)

    def add_step_indicator(self, step, thought):
        history = self.query_one("#history_container")
        history.mount(StepIndicator(step, thought))
        history.scroll_end(animate=False)

    def add_system_log(self, text):
        history = self.query_one("#history_container")
        history.mount(Label(text, classes="system_log"))
        history.scroll_end(animate=False)

    def update_status(self, text):
        self.sub_title = text

    def action_show_traceback(self):
        """Show the last traceback in a modal."""
        if self.last_traceback:
            self.push_screen(TracebackScreen(self.last_traceback))
        else:
            self.add_system_log("No traceback available.")

    def action_handle_escape(self):
        """Handle ESC key for pause/resume."""
        now = time.time()
        if now - self.last_esc_time < 0.5:
            # Double click detected
            if self.pause_event.is_set():
                self.pause_event.clear()
                self.update_status("PAUSED (Double-click ESC to resume)")
                self.add_system_log("⏸️  Agent execution paused.")
            else:
                self.pause_event.set()
                self.update_status("Agent Running...")
                self.add_system_log("▶️  Agent execution resumed.")
            self.last_esc_time = 0.0  # Reset
        else:
            self.last_esc_time = now

    @work(exclusive=True)
    async def run_agent_infrastructure(self):
        """Initialize DB, and Agent Graph."""
        try:
            # 1. Init Infra
            await global_stream_manager.init_db()

            web_backend = TavilyBackend()

            file_backend = LocalFileSystemBackend("./workspace", strict_read=False)
            runtime = LocalRuntime("./workspace")

            # Initialize MCP Manager
            mcp_manager = MCPManager()
            await mcp_manager.initialize()

            skill_manager = SkillManager()
            provider_manager = ModelProviderManager.from_file(self.args.providers_config)
            resolved_models = provider_manager.create_models(
                entrypoint="tui",
                profile_override=self.args.model_profile,
                provider_override=self.args.provider,
                model_override=self.args.model,
            )

            # Update UI directly since we are in async worker (main thread)
            self.query_one("#init_msg").update("✅ Environment Ready.")
            self.add_system_log(
                "Using Models: "
                f"planner={resolved_models.planner_provider}/{resolved_models.planner_model} "
                f"(profile={resolved_models.planner_profile}), "
                f"executor={resolved_models.executor_provider}/{resolved_models.executor_model} "
                f"(profile={resolved_models.executor_profile})"
            )

            async with aiosqlite.connect(DB_PATH, timeout=30) as conn:
                await conn.execute("PRAGMA journal_mode=WAL;")
                checkpointer = AsyncSqliteSaver(conn)

                # Use the new TUI Handler connected to this App instance
                handler = TUIHandler(self)

                # --- Tool Registration ---
                tool_registry = ToolRegistry()

                # Register Filesystem Tools
                tool_registry.register(FileReadTool(file_backend))
                tool_registry.register(FileWriteTool(file_backend))
                tool_registry.register(FileStrReplaceTool(file_backend))
                tool_registry.register(FileFindInContentTool(file_backend))
                tool_registry.register(FileFindByNameTool(file_backend))

                # Register Shell Tool
                tool_registry.register(ShellExecTool(file_backend))

                # Register Web Tool
                tool_registry.register(WebSearchTool(web_backend))
                tool_registry.register(WebFetchTool(web_backend))

                # Register Interaction Tools
                tool_registry.register(NotifyUserTool(handler))
                tool_registry.register(AskUserTool(handler))

                # Register Skill Tool
                tool_registry.register(SkillLoadTool(skill_manager))

                # Register MCP Tool
                tool_registry.register(MCPCallTool(mcp_manager))

                # Register Misc Tools
                tool_registry.register(IdleTool())

                # --- End Tool Registration ---

                app = build_agent_graph(
                    planner_model=resolved_models.planner,
                    executor_model=resolved_models.executor,
                    runtime=runtime,
                    checkpointer=checkpointer,
                    skill_manager=skill_manager,
                    mcp_manager=mcp_manager,
                    tool_registry=tool_registry
                )

                callbacks = []
                if self.args.verbose:
                    callbacks.append(TUILogger(self))
                config = {
                    "configurable": {"thread_id": self.thread_id},
                    "callbacks": callbacks
                }

                if self.args.checkpoint_id:
                    config["configurable"]["checkpoint_id"] = self.args.checkpoint_id
                    self.add_system_log(f"Time Traveling to checkpoint: {self.args.checkpoint_id} in thread: {self.thread_id}")
                elif self.args.thread_id:
                    self.add_system_log(f"Resuming from latest state in thread_id: {self.thread_id}")
                else:
                    self.add_system_log(f"Starting new session: {self.thread_id}")

                # Start the main loop
                await self.agent_execution_loop(app, self.thread_id, config)

            await mcp_manager.cleanup()

        except Exception as e:
            self.last_traceback = traceback.format_exc()
            self.add_system_log(f"❌ Critical Error: {str(e)} (Press F12 to view traceback)")
            self.update_status("Error Stopped")

    async def agent_execution_loop(self, app, thread_id, config):
        snapshot = await app.aget_state(config)
        initial_idx = snapshot.values.get("message_latest_idx", 0) if snapshot.values else 0

        stream = await global_stream_manager.sync_stream(thread_id, initial_idx)

        arg_input = None
        command_input = None

        # Determine initial input
        if snapshot.values:
            # We are resuming
            if not snapshot.next:
                # Previous task finished or we are at a "final" state without next steps
                self.add_system_log("Previous task finished/stopped.")
                self.agent_running = False
                # Wait for user to type in the TUI input box
                user_text = await self.app_inputs.get()
                self.agent_running = True
                self.update_status("Agent Running...")
                # Add new task to stream
                await stream.add_message_event_async(user_text)
                initial_idx += 1

                arg_input = {
                    "user_query": user_text,
                    "message_latest_idx": initial_idx,
                    "finished": False,
                    "is_step_completed": False
                }
            else:
                # Resume execution from where it left off
                arg_input = None
        else:
            # New Session
            self.add_system_log("👋 Welcome! Please enter your task:")
            self.agent_running = False
            # Wait for user to type in the TUI input box
            user_text = await self.app_inputs.get()
            self.agent_running = True
            self.update_status("Agent Running...")

            await stream.add_message_event_async(user_text)
            initial_idx = 1

            arg_input = {
                "user_query": user_text,
                "message_latest_idx": initial_idx,
                "plan": "",
                "current_step": "0",
                "finished": False,
                "thought": ""
            }

        while True:
            current_input = command_input if command_input is not None else arg_input

            self.agent_running = True
            async for event in app.astream(current_input, config=config):
                # Check for pause
                if not self.pause_event.is_set():
                    await self.pause_event.wait()
                pass

            # Remove checkpoint_id from config after the first execution
            # so we continue from the new state (latest) in subsequent iterations
            if "checkpoint_id" in config["configurable"]:
                del config["configurable"]["checkpoint_id"]

            # Clear inputs after consumption
            arg_input = None
            command_input = None

            # Check new state
            snapshot = await app.aget_state(config)

            if snapshot.next:
                # Check for interrupts (e.g. ask_user tool output)
                if snapshot.tasks and snapshot.tasks[0].interrupts:
                    interrupt_value = snapshot.tasks[0].interrupts[-1].value
                    # Assuming interrupt value structure matches what we expect (e.g. from ToolNode)
                    # Note: In your graph, you haven't explicitly used `interrupt`.
                    # But if you added HumanInTheLoop logic (checkpointer), it might appear.
                    # run_terminal.py had specific logic for this.
                    # If your ToolNode raises GraphInterrupt or returns specific state, handle it.
                    # For now, we assume standard flow or user interrupt via signal.

                    # If using `interrupt()` in tools (not seen in your code), handle here.
                    # If `run_terminal.py` logic relied on `snapshot.tasks[0].interrupts`:
                    if isinstance(interrupt_value, dict) and interrupt_value.get("type") == "ask_user":
                        self.add_chat_message(f"❓ Question: {interrupt_value.get("content")}", is_user=False)
                        if interrupt_value.get("attachments"):
                            self.app.call_from_thread(
                                self.app.add_system_log,
                                f"📎 Attachments: {interrupt_value.get("attachments")}"
                            )

                        self.update_status("Waiting for user answer..")
                        self.agent_running = False
                        user_text = await self.app_inputs.get()
                        self.agent_running = True
                        self.update_status("Agent Running...")
                        command_input = Command(resume=user_text)
                        continue

                # If there are next steps but no interrupt, it means we paused or finished a step (stream mode).
                # But `astream` loops until END or interrupt.
                # So if we are here, we probably hit an interrupt or the loop finished (if stream_mode="values"?)
                # LangGraph `astream` yields events. If it finishes, it means graph reached END or interrupt.

                # If snapshot.next is not empty, we are paused/interrupted.
                # If we are just proceeding to next step, `astream` would have continued.
                pass
            else:
                # Task Completed
                self.update_status(f"Task Complete")

                self.agent_running = False
                user_text = await self.app_inputs.get()
                self.agent_running = True
                self.update_status("Agent Running...")

                # Setup for next task
                # We need to get the latest index again because the graph execution increased it
                stream = await global_stream_manager.load_stream(thread_id)
                current_idx = len(stream.get_all_event())

                await stream.add_message_event_async(user_text)
                current_idx += 1

                arg_input = {
                    "user_query": user_text,
                    "finished": False,
                    "is_step_completed": False,
                    "message_latest_idx": current_idx
                }

if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Jack Agent TUI")
    parser.add_argument("--thread_id", type=str, help="Resume a specific thread ID", default=None)
    parser.add_argument("--checkpoint_id", type=str, help="Specific checkpoint ID to resume from.", default=None)
    parser.add_argument("--list", action="store_true", help="List all checkpoints for the given thread_id.")
    parser.add_argument("--provider", type=str, help="Provider name from providers.json", default=None)
    parser.add_argument("--model", type=str, help="Model name to pass to the selected provider", default=None)
    parser.add_argument("--model-profile", type=str, help="Model profile from providers.json", default=None)
    parser.add_argument("--providers-config", type=str, help="Path to providers.json", default="providers.json")
    parser.add_argument("--verbose", action="store_true", help="Enable detailed logging")
    args = parser.parse_args()

    app = AgentTUI(args)
    app.run()
