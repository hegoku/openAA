import sys
from types import SimpleNamespace
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent_service.session import derive_session_phase


def make_snapshot(*, values=None, next_value=None, interrupt_value=None):
    interrupts = []
    if interrupt_value is not None:
        interrupts.append(SimpleNamespace(value=interrupt_value))

    tasks = []
    if interrupts:
        tasks.append(SimpleNamespace(interrupts=interrupts))

    return SimpleNamespace(
        values=values,
        next=next_value,
        tasks=tasks,
    )


def test_derive_session_phase_for_new_session():
    phase = derive_session_phase("thread-1", make_snapshot())

    assert phase.status == "needs_input"
    assert phase.message_latest_idx == 0
    assert phase.question is None


def test_derive_session_phase_for_resumable_session():
    phase = derive_session_phase(
        "thread-1",
        make_snapshot(values={"message_latest_idx": 4}, next_value=("planner",)),
    )

    assert phase.status == "resumable"
    assert phase.message_latest_idx == 4
    assert phase.question is None


def test_derive_session_phase_for_waiting_user_interrupt():
    phase = derive_session_phase(
        "thread-1",
        make_snapshot(
            values={"message_latest_idx": 7},
            next_value=("executor_execute",),
            interrupt_value={
                "type": "ask_user",
                "content": "Need approval?",
                "attachments": ["plan.md"],
            },
        ),
    )

    assert phase.status == "waiting_user"
    assert phase.message_latest_idx == 7
    assert phase.question is not None
    assert phase.question.text == "Need approval?"
    assert phase.question.attachments == ["plan.md"]


def test_derive_session_phase_for_completed_session():
    phase = derive_session_phase(
        "thread-1",
        make_snapshot(values={"message_latest_idx": 9}, next_value=()),
    )

    assert phase.status == "completed"
    assert phase.message_latest_idx == 9
    assert phase.question is None
