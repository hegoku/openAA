import json
import sys
from pathlib import Path

import aiosqlite
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from event_stream_store import SqliteEventStreamManager


@pytest.mark.asyncio
async def test_plan_event_metadata_round_trip(tmp_path):
    db_path = tmp_path / "plan_events.db"
    manager = SqliteEventStreamManager(str(db_path))
    await manager.init_db()

    stream = await manager.load_stream("thread-1")
    await stream.add_plan_event_async(
        progress_summary="Apple data collection has not started yet; the next gap is current AAPL market evidence.",
        current_step="1",
        replan_reason="",
        steps=[
            {
                "id": "1",
                "title": "Gather Apple market data and news",
                "objective": "Collect enough current AAPL evidence for a later comparison against GOOGL.",
                "done_when": [
                    "Current valuation metrics are captured",
                    "Recent relevant news is captured",
                ],
                "status": "in_progress",
            },
            {
                "id": "2",
                "title": "Gather Google market data and news",
                "objective": "Collect enough current GOOGL evidence for a later comparison against AAPL.",
                "done_when": [
                    "Current valuation metrics are captured",
                    "Recent relevant news is captured",
                ],
                "status": "todo",
            },
        ],
    )

    manager._streams = {}
    reloaded_stream = await manager.load_stream("thread-1")
    plan_event = reloaded_stream.get_latest_plan()

    assert plan_event is not None
    assert plan_event.current_step == "1"
    assert plan_event.progress_summary == "Apple data collection has not started yet; the next gap is current AAPL market evidence."
    assert plan_event.replan_reason == ""
    current_step = plan_event.get_current_step_info()

    assert current_step is not None
    assert current_step["title"] == "Gather Apple market data and news"
    assert current_step["objective"] == "Collect enough current AAPL evidence for a later comparison against GOOGL."
    assert current_step["done_when"] == [
        "Current valuation metrics are captured",
        "Recent relevant news is captured",
    ]
    assert plan_event.steps[0]["id"] == "1"
    assert plan_event.steps[0]["status"] == "in_progress"
    assert "Progress Summary:Apple data collection has not started yet; the next gap is current AAPL market evidence." in plan_event.to_str()

    async with aiosqlite.connect(db_path) as conn:
        conn.row_factory = aiosqlite.Row
        cursor = await conn.execute("SELECT plan, progress_summary, replan_reason FROM event_store WHERE thread_id = ? ORDER BY position_idx ASC", ("thread-1",))
        rows = await cursor.fetchall()

    assert len(rows) == 1
    assert json.loads(rows[0]["plan"])[0]["id"] == "1"
    assert rows[0]["progress_summary"] == "Apple data collection has not started yet; the next gap is current AAPL market evidence."
    assert rows[0]["replan_reason"] == ""
