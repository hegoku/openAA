import asyncio
import os
import argparse
import aiosqlite
import signal
from datetime import datetime
from dotenv import load_dotenv
import readline

from langgraph.checkpoint.sqlite.aio import AsyncSqliteSaver
from langgraph.types import Command

from schemas import AgentState
from graph_nodes import build_agent_graph, global_feedback_manager
from event_stream_store import global_stream_manager
from interaction_handlers import TerminalHandler, TerminalColors
from callbacks import NodeLogger
from mcp_manager import MCPManager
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
# from agent_tools.mcp_wrapper import MCPToolWrapper # Prepared for future use

# Runtime Imports
from agent_runtimes import LocalRuntime

load_dotenv()

DB_PATH = "agent_state.db"

async def main():
    parser = argparse.ArgumentParser(description="Jack Agent CLI")
    parser.add_argument("--thread_id", type=str, help="Resume a specific thread ID", default=None)
    parser.add_argument("--checkpoint_id", type=str, help="Specific checkpoint ID to resume from.", default=None)
    parser.add_argument("--list", action="store_true", help="List all checkpoints for the given thread_id.")
    parser.add_argument("--provider", type=str, help="Provider name from providers.json", default=None)
    parser.add_argument("--model", type=str, help="Model name to pass to the selected provider", default=None)
    parser.add_argument("--model-profile", type=str, help="Model profile from providers.json", default=None)
    parser.add_argument("--providers-config", type=str, help="Path to providers.json", default="providers.json")
    parser.add_argument("--verbose", action="store_true", help="Enable detailed logging")
    args = parser.parse_args()

    # 1. Initialize Infrastructure
    await global_stream_manager.init_db()

    web_backend = TavilyBackend()

    file_backend = LocalFileSystemBackend('./workspace', strict_read=False)
    runtime = LocalRuntime('./workspace')

    print(f"Using Runtime: {runtime.__class__.__name__}")

    handler = TerminalHandler()
    provider_manager = ModelProviderManager.from_file(args.providers_config)
    resolved_models = provider_manager.create_models(
        entrypoint="main",
        profile_override=args.model_profile,
        provider_override=args.provider,
        model_override=args.model,
    )
    print(
        "Using Models: "
        f"planner={resolved_models.planner_provider}/{resolved_models.planner_model} "
        f"(profile={resolved_models.planner_profile}), "
        f"executor={resolved_models.executor_provider}/{resolved_models.executor_model} "
        f"(profile={resolved_models.executor_profile})"
    )

    # 3. Initialize Managers & Database
    mcp_manager = MCPManager()
    await mcp_manager.initialize()

    skill_manager = SkillManager()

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

    # Register MCP Tool (Standard Call)
    tool_registry.register(MCPCallTool(mcp_manager))

    # Register Misc Tools
    tool_registry.register(IdleTool())

    # --- End Tool Registration ---

    async with aiosqlite.connect(DB_PATH, timeout=30) as conn:
        await conn.execute("PRAGMA journal_mode=WAL;")
        checkpointer = AsyncSqliteSaver(conn)

        # 4. Build Graph (Passing tool_registry instead of raw VM/Handler)
        app = build_agent_graph(
            planner_model=resolved_models.planner,
            executor_model=resolved_models.executor,
            runtime=runtime,
            checkpointer=checkpointer,
            skill_manager=skill_manager,
            mcp_manager=mcp_manager,
            tool_registry=tool_registry
        )

        # 5. Session Setup
        thread_id = args.thread_id or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        callbacks = []
        if args.verbose:
            callbacks.append(NodeLogger())

        config = {
            "configurable": {"thread_id": thread_id},
            "callbacks": callbacks
        }

        # Signal Handling for Interrupts
        def handle_interrupt(sig, frame):
            print(f"\n{TerminalColors.YELLOW}[Interrupt] Agent paused. Enter your feedback/instruction:{TerminalColors.ENDC}")
            try:
                user_msg = input("> ")
                if user_msg:
                    loop = asyncio.get_event_loop()
                    asyncio.run_coroutine_threadsafe(global_feedback_manager.add_feedback(thread_id, user_msg), loop)
                    print(f"{TerminalColors.YELLOW}[Interrupt] Instruction recorded. It will be processed at the next checkpoint.{TerminalColors.ENDC}")
            except EOFError:
                pass

        signal.signal(signal.SIGINT, handle_interrupt)

        # 6. Checkpoint Listing
        if args.list:
            if not args.thread_id:
                print("Error: --thread_id is required when using --list")
                return
            print(f"{TerminalColors.BLUE}>>> Checkpoint History for thread_id: {thread_id} <<<{TerminalColors.ENDC}")
            async for state in app.aget_state_history(config):
                values = state.values or {}
                step = values.get("current_step", "N/A")
                summary = values.get("progress_summary", "")
                if summary:
                    summary = (summary[:50] + '...') if len(summary) > 50 else summary
                cp_id = state.config["configurable"].get("checkpoint_id")
                print(f"ID: {TerminalColors.GREEN}{cp_id}{TerminalColors.ENDC} | Step: {step} | Summary: {summary}")
            return

        # 7. Time Travel / Resume Logic
        if args.checkpoint_id:
            config["configurable"]["checkpoint_id"] = args.checkpoint_id
            print(f"{TerminalColors.BLUE}>>> Time Traveling to checkpoint: {args.checkpoint_id} in thread: {thread_id} <<<{TerminalColors.ENDC}")
        elif args.thread_id:
            print(f"{TerminalColors.BLUE}>>> Resuming from latest state in thread_id: {thread_id} <<<{TerminalColors.ENDC}")
        else:
            print(f"{TerminalColors.BLUE}>>> Starting new session: {thread_id} <<<{TerminalColors.ENDC}")

        # 8. Load State & Sync Stream
        snapshot = await app.aget_state(config)

        # Determine initial_idx based on SNAPSHOT, not arbitrary stream length
        initial_idx = 0
        if snapshot.values:
            initial_idx = snapshot.values.get("message_latest_idx", 0)

        # CRITICAL: Sync the stream to match the checkpoint's view of history
        # This handles Time Travel by truncating the in-memory stream if we went back in time
        stream = await global_stream_manager.sync_stream(thread_id, initial_idx)

        arg_input = None
        command_input = None

        # Determine initial input
        if snapshot.values:
            # We are resuming
            if not snapshot.next:
                 # Previous task finished or we are at a "final" state without next steps
                 print("Previous task finished/stopped. Enter new task:")
                 user_query = ""
                 while not user_query:
                    user_query = input("> ")
                 # Add new task to stream
                 await stream.add_message_event_async(user_query)
                 initial_idx += 1

                 arg_input = {
                    "user_query": user_query,
                    "message_latest_idx": initial_idx,
                    "finished": False,
                    "is_step_completed": False,
                    "current_step": "0",
                    "plan_steps": [],
                    "progress_summary": "",
                    "replan_reason": "",
                 }
            else:
                 # Resume execution from where it left off
                 arg_input = None
        else:
            # New Session
            print("\n👋 Welcome! Please enter your task:")
            user_query = ""
            while not user_query:
                user_query = input("> ")

            if user_query.lower() == 'exit':
                return

            await stream.add_message_event_async(user_query)
            initial_idx = 1

            arg_input = {
                "user_query": user_query,
                "message_latest_idx": initial_idx,
                "current_step": "0",
                "finished": False,
                "plan_steps": [],
                "progress_summary": "",
                "replan_reason": "",
            }

        # 9. Main Execution Loop
        while True:
            current_input = command_input if command_input is not None else arg_input

            async for event in app.astream(current_input, config=config):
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
                         print(f"\n{TerminalColors.WHITE}[Agent Question]:{TerminalColors.ENDC}\n{interrupt_value.get('content')}")
                         user_val = input("> ")
                         command_input = Command(resume=user_val)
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
                print(f"\n{TerminalColors.BRIGHT_MAGENTA}>>> Task Complete <<<{TerminalColors.ENDC}")

                while True:
                    user_query = input("\nInput your question or type `exit` to exit:\n")
                    if user_query != "":
                        break

                if user_query.lower() == 'exit':
                    break

                # Setup for next task
                # We need to get the latest index again because the graph execution increased it
                stream = await global_stream_manager.load_stream(thread_id)
                current_idx = len(stream.get_all_event())

                await stream.add_message_event_async(user_query)
                current_idx += 1

                arg_input = {
                    "user_query": user_query,
                    "finished": False,
                    "is_step_completed": False,
                    "message_latest_idx": current_idx,
                    "current_step": "0",
                    "plan_steps": [],
                    "progress_summary": "",
                    "replan_reason": "",
                }

    await mcp_manager.cleanup()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
