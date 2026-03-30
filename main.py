import argparse
import asyncio
import signal
from datetime import datetime
from uuid import uuid4

from dotenv import load_dotenv
import readline  # noqa: F401

from agent_service import (
    AgentKernel,
    ClientCommandEnvelope,
    KernelSettings,
    ServerEventEnvelope,
    SessionManager,
    SessionPhase,
)
from callbacks import NodeLogger
from interaction_handlers import TerminalColors

load_dotenv()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Jack Agent CLI")
    parser.add_argument("--thread_id", type=str, help="Resume a specific thread ID", default=None)
    parser.add_argument("--checkpoint_id", type=str, help="Specific checkpoint ID to resume from.", default=None)
    parser.add_argument("--list", action="store_true", help="List all checkpoints for the given thread_id.")
    parser.add_argument("--provider", type=str, help="Provider name from providers.json", default=None)
    parser.add_argument("--model", type=str, help="Model name to pass to the selected provider", default=None)
    parser.add_argument("--model-profile", type=str, help="Model profile from providers.json", default=None)
    parser.add_argument("--providers-config", type=str, help="Path to providers.json", default="providers.json")
    parser.add_argument("--verbose", action="store_true", help="Enable detailed logging")
    return parser


def prompt_non_empty(prompt_text: str) -> str:
    while True:
        value = input(prompt_text)
        if value:
            return value


def build_command(
    *,
    thread_id: str,
    command_type: str,
    payload: dict | None = None,
) -> ClientCommandEnvelope:
    return ClientCommandEnvelope(
        id=f"cmd_{uuid4().hex}",
        type=command_type,
        thread_id=thread_id,
        payload=payload or {},
    )


def phase_from_event(event: ServerEventEnvelope) -> SessionPhase:
    return SessionPhase.model_validate(event.payload["phase"])


def print_agent_message(event: ServerEventEnvelope) -> None:
    text = event.payload.get("text", "")
    attachments = event.payload.get("attachments") or []
    print(f"\n{TerminalColors.WHITE}[Agent Notify]: {text}{TerminalColors.ENDC}")
    if attachments:
        print(f"{TerminalColors.WHITE}[Attachments]: {attachments}{TerminalColors.ENDC}")


def print_error_event(event: ServerEventEnvelope) -> None:
    payload = event.payload
    error_payload = payload.get("error") if isinstance(payload.get("error"), dict) else payload
    message = error_payload.get("message", "Unknown error")
    code = error_payload.get("code", "error")
    print(f"\n{TerminalColors.RED}[{code}] {message}{TerminalColors.ENDC}")


async def print_checkpoint_history(manager: SessionManager, thread_id: str) -> None:
    print(
        f"{TerminalColors.BLUE}>>> Checkpoint History for thread_id: "
        f"{thread_id} <<<{TerminalColors.ENDC}"
    )
    async for state in manager.list_checkpoint_history(thread_id):
        values = state.values or {}
        step = values.get("current_step", "N/A")
        summary = values.get("progress_summary", "")
        if summary:
            summary = (summary[:50] + "...") if len(summary) > 50 else summary
        checkpoint_id = state.config["configurable"].get("checkpoint_id")
        print(
            f"ID: {TerminalColors.GREEN}{checkpoint_id}{TerminalColors.ENDC} | "
            f"Step: {step} | Summary: {summary}"
        )


async def wait_for_snapshot(
    manager: SessionManager,
    subscription,
    command: ClientCommandEnvelope,
    running_state: dict[str, bool],
) -> SessionPhase:
    running_state["active"] = True
    try:
        await manager.dispatch(command)
        while True:
            event = await subscription.get()
            if event.type == "agent.message":
                print_agent_message(event)
                continue
            if event.type in {"error", "run.failed"}:
                print_error_event(event)
                continue
            if event.type == "session.snapshot":
                return phase_from_event(event)
    finally:
        running_state["active"] = False


async def main() -> None:
    args = build_parser().parse_args()
    thread_id = args.thread_id or datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    kernel = AgentKernel(
        KernelSettings(
            providers_config=args.providers_config,
            provider=args.provider,
            model=args.model,
            model_profile=args.model_profile,
        )
    )
    manager = SessionManager(
        kernel=kernel,
        entrypoint="main",
        callbacks_factory=(lambda _thread_id: [NodeLogger()]) if args.verbose else None,
    )
    await manager.start()

    running_state = {"active": False}

    try:
        print(f"Using Runtime: {kernel.runtime_name}")

        if args.list:
            if not args.thread_id:
                print("Error: --thread_id is required when using --list")
                return
            await print_checkpoint_history(manager, thread_id)
            return

        subscription = await manager.subscribe(
            thread_id,
            checkpoint_id=args.checkpoint_id,
        )
        initial_event = await subscription.get()
        phase = phase_from_event(initial_event)

        print(await manager.models_banner(thread_id, checkpoint_id=args.checkpoint_id))

        if args.checkpoint_id:
            print(
                f"{TerminalColors.BLUE}>>> Time Traveling to checkpoint: {args.checkpoint_id} "
                f"in thread: {thread_id} <<<{TerminalColors.ENDC}"
            )
        elif args.thread_id:
            print(
                f"{TerminalColors.BLUE}>>> Resuming from latest state in thread_id: "
                f"{thread_id} <<<{TerminalColors.ENDC}"
            )
        else:
            print(
                f"{TerminalColors.BLUE}>>> Starting new session: "
                f"{thread_id} <<<{TerminalColors.ENDC}"
            )

        loop = asyncio.get_running_loop()

        def handle_interrupt(sig, frame):  # noqa: ANN001, ARG001
            if not running_state["active"]:
                return
            print(
                f"\n{TerminalColors.YELLOW}[Interrupt] Agent paused. "
                f"Enter your feedback/instruction:{TerminalColors.ENDC}"
            )
            try:
                user_msg = input("> ")
            except EOFError:
                return
            if user_msg:
                asyncio.run_coroutine_threadsafe(
                    manager.dispatch(
                        build_command(
                            thread_id=thread_id,
                            command_type="user.feedback",
                            payload={"text": user_msg},
                        )
                    ),
                    loop,
                )
                print(
                    f"{TerminalColors.YELLOW}[Interrupt] Instruction recorded. "
                    f"It will be processed at the next checkpoint.{TerminalColors.ENDC}"
                )

        signal.signal(signal.SIGINT, handle_interrupt)

        while True:
            if phase.status == "resumable":
                phase = await wait_for_snapshot(
                    manager,
                    subscription,
                    build_command(thread_id=thread_id, command_type="session.resume"),
                    running_state,
                )
                continue

            if phase.status == "waiting_user":
                question = phase.question
                if question is not None:
                    print(
                        f"\n{TerminalColors.WHITE}[Agent Question]:{TerminalColors.ENDC}\n"
                        f"{question.text}"
                    )
                    if question.attachments:
                        print(
                            f"{TerminalColors.WHITE}[Attachments]: "
                            f"{question.attachments}{TerminalColors.ENDC}"
                        )

                user_value = prompt_non_empty("> ")
                if user_value.lower() == "exit":
                    break
                phase = await wait_for_snapshot(
                    manager,
                    subscription,
                    build_command(
                        thread_id=thread_id,
                        command_type="user.answer",
                        payload={"text": user_value},
                    ),
                    running_state,
                )
                continue

            if phase.status in {"completed", "failed"}:
                print(f"\n{TerminalColors.BRIGHT_MAGENTA}>>> Task Complete <<<{TerminalColors.ENDC}")
                user_query = prompt_non_empty("\nInput your question or type `exit` to exit:\n")
            else:
                print("\n👋 Welcome! Please enter your task:")
                user_query = prompt_non_empty("> ")

            if user_query.lower() == "exit":
                break

            phase = await wait_for_snapshot(
                manager,
                subscription,
                build_command(
                    thread_id=thread_id,
                    command_type="user.message",
                    payload={"text": user_query},
                ),
                running_state,
            )
    finally:
        await manager.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
