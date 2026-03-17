import aiosqlite
import json
from abc import ABC, abstractmethod
from typing import List, Dict, Any, Optional
from datetime import datetime

# Import the original Event class definitions
from event_stream import (
    EventStream, 
    Event, 
    ActionEvent, 
    ObservationEvent, 
    PlanEvent, 
    MessageEvent, 
    CommonEvent, 
    EventWithStep,
    EventStore,
    AsyncEventStore,
    MCPSourceEvent
)

class FileEventStore(EventStore):
    def __init__(self, filepath: str, stream: EventStream):
        self.filepath = filepath
        self.stream = stream

    def save_event(self, event: Event, idx: int):
        with open(self.filepath, 'a') as f:
            if isinstance(event, EventWithStep):
                f.write(event.step)
            if isinstance(event, ObservationEvent):
                f.write(",")
                f.write(f"Action:{event.action_id}")
            f.write(self.stream.event_to_str(event)+"------\n")

    def update_event(self, event: Event, idx: int):
        # Full rewrite
        with open(self.filepath, 'w') as f:
            for ev in self.stream.get_all_event():
                if isinstance(ev, EventWithStep):
                    f.write(ev.step)
                if isinstance(ev, ObservationEvent):
                    f.write(",")
                    f.write(f"Action:{ev.action_id}")
                f.write(self.stream.event_to_str(ev)+"------\n")

class AsyncSqliteEventStore(AsyncEventStore):
    def __init__(self, manager: 'SqliteEventStreamManager', thread_id: str):
        self.manager = manager
        self.thread_id = thread_id

    async def save_event(self, event: Event, idx: int):
        await self.manager.save_event(self.thread_id, event, idx)

    async def update_event(self, event: Event, idx: int):
        await self.manager.update_event(self.thread_id, event, idx)

class BaseEventStreamStore(ABC):
    @abstractmethod
    async def save_event(self, thread_id: str, event: Event, idx: int):
        pass
    
    @abstractmethod
    async def load_stream(self, thread_id: str) -> EventStream:
        pass
        
    @abstractmethod
    async def sync_stream(self, thread_id: str, state_idx: int) -> EventStream:
        pass

class SqliteEventStreamManager(BaseEventStreamStore):
    """
    Structured Event storage backed by SQLite.
    Uses aiosqlite for async access to avoid blocking the event loop
    and causing database locks.
    """
    def __init__(self, db_path: str):
        self.db_path = db_path
        self._streams: Dict[str, EventStream] = {} # In-memory cache

    async def init_db(self):
        """
        Initialize the wide-table schema.
        """
        async with aiosqlite.connect(self.db_path, timeout=30) as conn:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("""
                CREATE TABLE IF NOT EXISTS event_store (
                    thread_id TEXT,
                    position_idx INTEGER,
                    event_type TEXT,
                    timestamp TEXT,
                    
                    -- Common / WithStep Fields
                    step TEXT,
                    content TEXT,
                    
                    -- ActionEvent Fields
                    tool_name TEXT,
                    parameters TEXT,  -- JSON String
                    
                    -- ObservationEvent Fields
                    action_id INTEGER,
                    is_compression INTEGER, -- 0 or 1
                    
                    -- PlanEvent Fields
                    plan TEXT, -- JSON string of structured steps
                    progress_summary TEXT,
                    replan_reason TEXT,
                    
                    PRIMARY KEY (thread_id, position_idx)
                )
            """)
            await self._ensure_column(conn, "event_store", "plan", "TEXT")
            await self._ensure_column(conn, "event_store", "progress_summary", "TEXT")
            await self._ensure_column(conn, "event_store", "replan_reason", "TEXT")
            await conn.commit()

    async def load_stream(self, thread_id: str) -> EventStream:
        """
        Load and reconstruct an EventStream.
        """
        if thread_id in self._streams:
            return self._streams[thread_id]

        stream = EventStream()
        
        sqlite_store = AsyncSqliteEventStore(self, thread_id)
        stream.mount(sqlite_store)
        
        events = await self._load_events_from_db(thread_id)
        if events:
            stream._event_list = events
            self._recalculate_indices(stream)
        
        self._streams[thread_id] = stream
        return stream

    async def sync_stream(self, thread_id: str, state_idx: int) -> EventStream:
        """
        Sync the in-memory stream to the specified state index.
        """
        stream = await self.load_stream(thread_id)
        current_len = len(stream._event_list)
        
        if current_len > state_idx:
            stream._event_list = stream._event_list[:state_idx]
            self._recalculate_indices(stream)
            
        return stream

    async def save_event(self, thread_id: str, event: Event, idx: int):
        """
        Decompose a single Event and persist it to the database.
        """
        row_data = self._prepare_row_data(thread_id, event, idx)

        query = """
            INSERT INTO event_store (
                thread_id, position_idx, event_type, timestamp,
                step, content, tool_name, parameters,
                action_id, is_compression, plan, progress_summary, replan_reason
            ) VALUES (
                :thread_id, :position_idx, :event_type, :timestamp,
                :step, :content, :tool_name, :parameters,
                :action_id, :is_compression, :plan, :progress_summary, :replan_reason
            )
        """
        
        async with aiosqlite.connect(self.db_path, timeout=30) as conn:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute(
                "DELETE FROM event_store WHERE thread_id = ? AND position_idx >= ?",
                (thread_id, idx)
            )
            await conn.execute(query, row_data)
            await conn.commit()

    async def update_event(self, thread_id: str, event: Event, idx: int):
        """
        Update the Event at the specified position.
        """
        row_data = self._prepare_row_data(thread_id, event, idx)
        
        query = """
            UPDATE event_store SET
                event_type = :event_type,
                timestamp = :timestamp,
                step = :step,
                content = :content,
                tool_name = :tool_name,
                parameters = :parameters,
                action_id = :action_id,
                is_compression = :is_compression,
                plan = :plan,
                progress_summary = :progress_summary,
                replan_reason = :replan_reason
            WHERE thread_id = :thread_id AND position_idx = :position_idx
        """
        
        async with aiosqlite.connect(self.db_path, timeout=30) as conn:
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute(query, row_data)
            await conn.commit()

    def _prepare_row_data(self, thread_id: str, event: Event, idx: int) -> dict:
        row_data = {
            "thread_id": thread_id,
            "position_idx": idx,
            "event_type": event.type,
            "timestamp": event.timestamp,
            "step": None, "content": None, 
            "tool_name": None, "parameters": None,
            "action_id": None, "is_compression": 0,
            "plan": None,
            "progress_summary": None, "replan_reason": None,
        }

        if isinstance(event, EventWithStep):
            row_data["step"] = event.step
            
        if isinstance(event, ActionEvent):
            row_data["tool_name"] = event.tool_name
            row_data["parameters"] = json.dumps(event.parameters, ensure_ascii=False)
            
        elif isinstance(event, ObservationEvent):
            row_data["action_id"] = event.action_id
            row_data["content"] = event.content
            if getattr(event, "is_compression", False):
                row_data["is_compression"] = 1
                
        elif isinstance(event, PlanEvent):
            row_data["step"] = event.current_step
            row_data["plan"] = json.dumps(event.steps, ensure_ascii=False)
            row_data["progress_summary"] = event.progress_summary
            row_data["replan_reason"] = event.replan_reason
            
        elif isinstance(event, MessageEvent):
            row_data["content"] = event.content
            
        elif isinstance(event, CommonEvent):
            row_data["content"] = event.content

        elif isinstance(event, MCPSourceEvent):
            row_data["step"] = event.step
            row_data["parameters"] = json.dumps(event.tools, ensure_ascii=False)
            
        return row_data

    async def _load_events_from_db(self, thread_id: str) -> List[Event]:
        async with aiosqlite.connect(self.db_path, timeout=30) as conn:
            await conn.execute("PRAGMA journal_mode=WAL;")
            conn.row_factory = aiosqlite.Row
            cursor = await conn.execute(
                "SELECT * FROM event_store WHERE thread_id = ? ORDER BY position_idx ASC",
                (thread_id,)
            )
            rows = await cursor.fetchall()
            
        events = []
        for row in rows:
            event_type = row["event_type"]
            event = None
            
            if event_type == 'Action':
                params = json.loads(row["parameters"]) if row["parameters"] else {}
                event = ActionEvent(
                    step=row["step"], 
                    tool_name=row["tool_name"], 
                    parameters=params
                )
            elif event_type == 'Observation':
                event = ObservationEvent(
                    step=row["step"],
                    action_id=row["action_id"],
                    content=row["content"]
                )
                if row["is_compression"]:
                    event.is_compression = True
            elif event_type == 'Plan':
                steps = json.loads(row["plan"]) if row["plan"] else []
                event = PlanEvent(
                    progress_summary=row["progress_summary"] or "",
                    current_step=row["step"],
                    replan_reason=row["replan_reason"] or "",
                    steps=steps,
                )
            elif event_type == 'Message':
                event = MessageEvent(content=row["content"])
            elif event_type == 'MCP Source':
                tools = json.loads(row["parameters"]) if row["parameters"] else []
                event = MCPSourceEvent(
                    step=row["step"],
                    tools=tools
                )
            else:
                event = CommonEvent(
                    type=event_type,
                    content=row["content"],
                    step=row["step"]
                )
            
            if event and row["timestamp"]:
                event.timestamp = row["timestamp"]
            if event:
                events.append(event)
                
        return events


    def _recalculate_indices(self, stream: EventStream):
        stream._latest_plan_idx = -1
        stream._latest_action_idx = -1
        stream._latest_observation_idx = -1
        
        for idx, event in enumerate(stream._event_list):
            if isinstance(event, PlanEvent):
                stream._latest_plan_idx = idx
            elif isinstance(event, ActionEvent):
                stream._latest_action_idx = idx
            elif isinstance(event, ObservationEvent):
                stream._latest_observation_idx = idx

    async def _ensure_column(self, conn: aiosqlite.Connection, table_name: str, column_name: str, column_type: str):
        cursor = await conn.execute(f"PRAGMA table_info({table_name})")
        rows = await cursor.fetchall()
        if any(row[1] == column_name for row in rows):
            return
        await conn.execute(f"ALTER TABLE {table_name} ADD COLUMN {column_name} {column_type}")

# Global singleton
global_stream_manager = SqliteEventStreamManager(db_path="agent_state.db")
