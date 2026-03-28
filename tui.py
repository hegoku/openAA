import argparse
import asyncio
import threading
import time
import traceback
from datetime import datetime

from dotenv import load_dotenv

from textual import work
from textual.app import App, ComposeResult
from textual.binding import Binding
from textual.containers import Container, Vertical, VerticalScroll
from textual.screen import ModalScreen
from textual.widgets import Footer, Header, Input, Label, Log, Static

from agent_service.kernel import AgentKernel, KernelSettings, SessionOpenOptions
from interaction_handlers import TUIHandler
from tui_components import ChatMessage, ModelLog, StepIndicator, TUILogger, ToolLog

load_dotenv()


class TracebackScreen(ModalScreen):
    """Screen to display exception traceback."""

    BINDINGS = [("escape", "dismiss", "Close")]

    def __init__(self, tb_text: str):
        super().__init__()
        self.tb_text = tb_text

    def compose(self) -> ComposeResult:
        with Vertical(id="traceback_container"):
            yield Label("[bold red]An error occurred! Press ESC to close.[/]", classes="error_header")
            log = Log(highlight=True, id="traceback_log")
            log.write(self.tb_text)
            yield log

    def on_mount(self):
        self.query_one(Log).write(self.tb_text)

    async def action_dismiss(self, result=None):
        self.dismiss(result)


class AgentTUI(App):
    """Jack Agent TUI Application."""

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
        self.app_inputs: asyncio.Queue[str | None] = asyncio.Queue()
        self.last_traceback = None
        self.last_esc_time = 0.0
        self.pause_event = asyncio.Event()
        self.pause_event.set()
        self.kernel: AgentKernel | None = None
        self.session = None

    def compose(self) -> ComposeResult:
        yield Header(show_clock=True)

        with VerticalScroll(id="history_container"):
            yield Static("Initializing Agent Environment...", id="init_msg", classes="system_log")

        with Container(id="input_area"):
            yield Input(placeholder="Type your instruction here (or 'exit' to quit)...", id="user_input")

        yield Footer()

    def on_mount(self):
        self.title = "Jack Agent (TUI Mode)"
        self.query_one("#user_input").focus()
        self.run_agent_infrastructure()

    def call_from_thread(self, callback, *args, **kwargs):
        if threading.current_thread() is threading.main_thread():
            return callback(*args, **kwargs)
        return super().call_from_thread(callback, *args, **kwargs)

    async def on_input_submitted(self, message: Input.Submitted):
        user_text = message.value
        if not user_text:
            return

        if user_text.strip().lower() in ("quit", "exit"):
            await self.app_inputs.put(None)
            self.exit()
            return

        message.input.value = ""
        self.add_chat_message(user_text, is_user=True)

        if self.agent_running and self.session is not None:
            await self.session.add_feedback(user_text)
            self.add_system_log("Feedback queued (will be processed at next step)...")
        else:
            await self.app_inputs.put(user_text)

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
        if self.last_traceback:
            self.push_screen(TracebackScreen(self.last_traceback))
        else:
            self.add_system_log("No traceback available.")

    def action_handle_escape(self):
        now = time.time()
        if now - self.last_esc_time < 0.5:
            if self.pause_event.is_set():
                self.pause_event.clear()
                self.update_status("PAUSED (Double-click ESC to resume)")
                self.add_system_log("⏸️  Agent execution paused.")
            else:
                self.pause_event.set()
                self.update_status("Agent Running...")
                self.add_system_log("▶️  Agent execution resumed.")
            self.last_esc_time = 0.0
            return

        self.last_esc_time = now

    @work(exclusive=True)
    async def run_agent_infrastructure(self):
        try:
            self.kernel = AgentKernel(
                KernelSettings(
                    providers_config=self.args.providers_config,
                    provider=self.args.provider,
                    model=self.args.model,
                    model_profile=self.args.model_profile,
                )
            )
            await self.kernel.start()

            self.query_one("#init_msg").update("✅ Environment Ready.")
            self.add_system_log(f"Using Runtime: {self.kernel.runtime_name}")

            self.session = await self.kernel.open_session(
                handler=TUIHandler(self),
                options=SessionOpenOptions(
                    entrypoint="tui",
                    thread_id=self.thread_id,
                    checkpoint_id=self.args.checkpoint_id,
                    callbacks=[TUILogger(self)] if self.args.verbose else [],
                ),
            )

            self.add_system_log(self.session.models_banner)

            if self.args.list:
                if not self.args.thread_id:
                    self.add_system_log("Error: --thread_id is required when using --list")
                    self.update_status("Error Stopped")
                    return
                await self.render_checkpoint_history()
                self.update_status("Checkpoint History")
                return

            if self.args.checkpoint_id:
                self.add_system_log(
                    f"Time Traveling to checkpoint: {self.args.checkpoint_id} in thread: {self.thread_id}"
                )
            elif self.args.thread_id:
                self.add_system_log(f"Resuming from latest state in thread: {self.thread_id}")
            else:
                self.add_system_log(f"Starting new session: {self.thread_id}")

            await self.agent_execution_loop()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.last_traceback = traceback.format_exc()
            self.add_system_log(f"❌ Critical Error: {exc} (Press F12 to view traceback)")
            self.update_status("Error Stopped")
        finally:
            if self.session is not None:
                await self.session.close()
            if self.kernel is not None:
                await self.kernel.close()

    async def render_checkpoint_history(self):
        async for state in self.session.list_checkpoint_history():
            values = state.values or {}
            step = values.get("current_step", "N/A")
            summary = values.get("progress_summary", "")
            if summary:
                summary = (summary[:50] + "...") if len(summary) > 50 else summary
            checkpoint_id = state.config["configurable"].get("checkpoint_id")
            self.add_system_log(f"ID: {checkpoint_id} | Step: {step} | Summary: {summary}")

    async def agent_execution_loop(self):
        phase = await self.session.refresh_phase()

        while True:
            if phase.status == "resumable":
                self.agent_running = True
                self.update_status("Agent Running...")
                await self._wait_if_paused()
                phase = await self.session.resume(on_event=self._wait_if_paused)
                continue

            if phase.status == "waiting_user":
                question = phase.question
                if question is not None:
                    self.add_chat_message(f"Question: {question.text}", is_user=False)
                    if question.attachments:
                        self.add_system_log(f"Attachments: {question.attachments}")

                self.update_status("Waiting for user answer...")
                self.agent_running = False
                user_text = await self.app_inputs.get()
                if user_text is None:
                    break

                self.agent_running = True
                self.update_status("Agent Running...")
                await self._wait_if_paused()
                phase = await self.session.answer_user(user_text, on_event=self._wait_if_paused)
                continue

            self.agent_running = False
            if phase.status == "completed":
                self.update_status("Task Complete")
                self.add_system_log("Previous task finished/stopped. Enter a new task.")
            else:
                self.add_system_log("👋 Welcome! Please enter your task:")

            user_text = await self.app_inputs.get()
            if user_text is None:
                break

            self.agent_running = True
            self.update_status("Agent Running...")
            await self._wait_if_paused()
            phase = await self.session.submit_user_message(user_text, on_event=self._wait_if_paused)

    async def _wait_if_paused(self):
        await self.pause_event.wait()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Jack Agent TUI")
    parser.add_argument("--thread_id", type=str, help="Resume a specific thread ID", default=None)
    parser.add_argument("--checkpoint_id", type=str, help="Specific checkpoint ID to resume from.", default=None)
    parser.add_argument("--list", action="store_true", help="List all checkpoints for the given thread_id.")
    parser.add_argument("--provider", type=str, help="Provider name from providers.json", default=None)
    parser.add_argument("--model", type=str, help="Model name to pass to the selected provider", default=None)
    parser.add_argument("--model-profile", type=str, help="Model profile from providers.json", default=None)
    parser.add_argument("--providers-config", type=str, help="Path to providers.json", default="providers.json")
    parser.add_argument("--verbose", action="store_true", help="Enable detailed logging")
    return parser


if __name__ == "__main__":
    app = AgentTUI(build_parser().parse_args())
    app.run()
