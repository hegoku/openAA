from datetime import datetime
from typing import Any, List, Dict
from textual.app import ComposeResult
from textual.widgets import Static, Collapsible, Label, Markdown, Button
from textual.containers import Vertical
from rich.text import Text
from rich.markdown import Markdown as RichMarkdown
from rich.syntax import Syntax
from rich.panel import Panel

from langchain_core.messages.ai import UsageMetadata
from callbacks import BaseNodeLogger

class ChatMessage(Static):
    """Display a text message from the user or the agent."""
    def __init__(self, content: str, is_user: bool = False, **kwargs):
        super().__init__(**kwargs)
        self.content = content
        self.is_user = is_user

    def compose(self) -> ComposeResult:
        color = "green" if self.is_user else "cyan"
        title = "User" if self.is_user else "Agent"
        # Use a Rich Panel for styling and RichMarkdown for content rendering
        yield Static(Panel(RichMarkdown(self.content), title=title, border_style=color, title_align="left"))

class ToolLog(Static):
    """
    Display a tool call and its result, collapsed by default.
    """
    def __init__(self, tool_name: str, tool_input: str, tool_output: str, **kwargs):
        super().__init__(**kwargs)
        self.tool_name = tool_name
        self.tool_input = tool_input
        self.tool_output = tool_output

    def compose(self) -> ComposeResult:
        # Show the tool name in the title
        title_str = f"🔧 Tool Call: {self.tool_name}"
        
        # Content area
        content_lines = []
        content_lines.append(f"**Input:**\n```json\n{self.tool_input}\n```")
        content_lines.append(f"**Output:**\n```\n{self.tool_output}\n```")
        
        full_content = "\n".join(content_lines)

        # Use Collapsible for expand/collapse behavior
        with Collapsible(title=title_str, collapsed=True):
            yield Markdown(full_content)

class ModelLog(Static):
    """
    Display detailed model call information (Raw Output + Parsed Output).
    Styled consistently with ToolLog and collapsed by default.
    """
    def __init__(self, node_name: str, raw_output: str, parsed_output: Any, **kwargs):
        super().__init__(**kwargs)
        self.node_name = node_name
        self.raw_output = raw_output
        self.parsed_output = parsed_output

    def _format_parsed(self, parsed: Any) -> str:
        if isinstance(parsed, dict):
             lines = []
             for k, v in parsed.items():
                 lines.append(f"- **{k}**: {v}")
             return "\n".join(lines)
        elif hasattr(parsed, "__dict__"):
             lines = []
             for k, v in vars(parsed).items():
                 lines.append(f"- **{k}**: {v}")
             return "\n".join(lines)
        else:
            return str(parsed)

    def compose(self) -> ComposeResult:
        title = f"🧠 Model Debug: {self.node_name}"
        
        parsed_str = self._format_parsed(self.parsed_output)
        
        content_lines = []
        content_lines.append(f"**Parsed:**\n{parsed_str}")
        content_lines.append(f"**Raw Output:**\n```\n{self.raw_output}\n```")
        
        full_content = "\n\n".join(content_lines)
        
        with Collapsible(title=title, collapsed=True):
            yield Markdown(full_content)

class StepIndicator(Static):
    """Display the current planner step or thought."""
    def __init__(self, step: str, thought: str, **kwargs):
        super().__init__(**kwargs)
        self.step = step
        self.thought = thought

    def compose(self) -> ComposeResult:
        text = f"🤔 **Step {self.step}:** {self.thought}"
        # Use Rich Panel + RichMarkdown for rendering within the StepIndicator Static widget
        yield Static(Panel(RichMarkdown(text), border_style="yellow"))

class TUILogger(BaseNodeLogger):
    """
    Logger adapter for Textual.
    Instead of printing directly, it mounts UI components through the app.
    """
    def __init__(self, app_instance):
        self.app = app_instance
        self.current_tool_name = None
        self.current_tool_input = None

    def on_node_start(self, node_name: str, state: Dict[str, Any]):
        step = state.get("current_step", "N/A")
        # Show node entry information
        self.app.call_from_thread(
            self.app.add_system_log, 
            f"🏁 Entering Node: {node_name} (Step {step})"
        )

    def on_compression_start(self, thread_id: str):
        self.app.call_from_thread(
            self.app.add_system_log, 
            f"🧹 Compressing history for thread {thread_id}..."
        )

    def on_feedback_received(self, node_name: str, feedbacks: List[str]):
        for fb in feedbacks:
            self.app.call_from_thread(
                self.app.add_system_log, 
                f"Received Feedback in {node_name}: {fb}"
            )

    def on_compression_end(self, thread_id: str, observation_idx: int, reduced_tokens: int, method: str):
        self.app.call_from_thread(
            self.app.add_system_log, 
            f"🧹 Compressed history idx:{observation_idx} (saved {reduced_tokens} tokens) using {method}"
        )

    def on_model_request(self, node_name: str):
        self.app.call_from_thread(
            self.app.add_system_log,
            f"⏳ {node_name}: waiting for model response..."
        )

    def on_model_wrap(self, node_name: str, raw_output: str, parsed_output: Any, usage_meta: UsageMetadata = None, internal_think: str = ''):
        input_token = 0
        output_token = 0
        total_token = 0
        if usage_meta:
            input_token = usage_meta.get('input_tokens', 0)
            output_token = usage_meta.get('output_tokens', 0)
            total_token = usage_meta.get('total_tokens', 0)
        self.app.call_from_thread(
            self.app.add_model_log,
            node_name,
            raw_output,
            parsed_output
        )

    def on_tool_start(self, tool_name: str, tool_args: Any):
        self.current_tool_name = tool_name
        self.current_tool_input = str(tool_args)
        # Show the running state in the UI
        self.app.call_from_thread(
            self.app.update_status, f"Running tool: {tool_name}..."
        )

    def on_tool_end(self, output: str):
        if self.current_tool_name:
            # Create the collapsible tool log block
            self.app.call_from_thread(
                self.app.add_tool_log,
                self.current_tool_name,
                self.current_tool_input,
                str(output)
            )
            self.app.call_from_thread(self.app.update_status, "Agent Running...")
            self.current_tool_name = None
            self.current_tool_input = None

    def on_context_usage(self, node_name: str, usage: Dict[str, int]):
        total = usage['total'] or 1
        sys_pct = (usage['system'] / total) * 100
        skill_pct = (usage['skills'] / total) * 100
        tool_pct = (usage['tools'] / total) * 100
        evt_pct = (usage['events'] / total) * 100

        # Create a simplified display for the TUI system log
        log_msg = (
            f"📊 {node_name} Context: {total} toks "
            f"[Sys:{sys_pct:.0f}%|Skl:{skill_pct:.0f}%|Tul:{tool_pct:.0f}%|Evt:{evt_pct:.0f}%]"
        )
        self.app.call_from_thread(self.app.add_system_log, log_msg)
