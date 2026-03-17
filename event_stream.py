from datetime import datetime, timezone
from abc import ABC, abstractmethod
from typing import Any, List, Optional, Union
import asyncio
import json

class Event(ABC):
	def __init__(self, type: str):
		utc_now = datetime.now(timezone.utc)
		utc_str = utc_now.isoformat()
		self.timestamp = utc_str
		self.type = type

	@abstractmethod
	def to_str(self) -> str:
		raise NotImplementedError("to_str doesn't implemented")
	
class EventWithStep(Event):
	def __init__(self, type: str, step: str):
		super().__init__(type)
		self.step = step

class CommonEvent(Event):
	def __init__(self, type:str, content: str, step: str | None = None):
		super().__init__(type)
		self.content = content
		self.step = step

	def to_str(self) -> str:
		return self.content

class ActionEvent(EventWithStep):
	def __init__(self, step: str, tool_name: str, parameters: dict):
		super().__init__('Action', step)
		self.tool_name = tool_name
		self.parameters = parameters
		self.step = step

	def to_str(self):
		display_params = {}
		for k, v in self.parameters.items():
			if isinstance(v, str) and len(v) > 50:
				display_params[k] = v[:50] + "..."
			else:
				display_params[k] = v
		return f"{self.tool_name}\nArgs: {display_params}"

class ObservationEvent(EventWithStep):
	def __init__(self, step: str, action_id: int, content: str):
		super().__init__('Observation', step)
		self.action_id = action_id
		self.step = step
		self.content = content

		self.is_compression = False
		self.history = None
	
	def to_str(self):
		return self.content

class PlanEvent(Event):
	def __init__(
		self,
		progress_summary: str,
		current_step: str,
		replan_reason: str = "",
		steps: Optional[List[dict[str, Any]]] = None,
	):
		super().__init__('Plan')
		self.current_step = current_step
		self.progress_summary = progress_summary
		self.replan_reason = replan_reason
		self.steps = steps or []
	
	def get_current_step_info(self) -> dict[str, Any] | None:
		for step in self.steps:
			if str(step.get("id", "")) == str(self.current_step):
				return step
		return None

	def _render_steps(self) -> str:
		if not self.steps:
			return "No structured steps available."

		lines = []
		status_map = {
			"todo": "TODO",
			"in_progress": "IN_PROGRESS",
			"done": "DONE",
			"failed": "FAILED",
		}
		for step in self.steps:
			status = status_map.get(str(step.get("status", "")).lower(), str(step.get("status", "")).upper() or "TODO")
			title = step.get("title", "")
			lines.append(f"{step.get('id', '?')}. [{status}] {title}".rstrip())
			objective = step.get("objective")
			if objective:
				lines.append(f"Objective: {objective}")
			done_when = step.get("done_when") or []
			if done_when:
				lines.append(f"Done When: {json.dumps(done_when, ensure_ascii=False)}")
		return "\n".join(lines)

	def to_str(self):
		parts = [f"Progress Summary:{self.progress_summary}"]
		if self.replan_reason:
			parts.append(f"Replan Reason:{self.replan_reason}")
		parts.extend([
			"Steps:",
			self._render_steps(),
			f"Current Step:{self.current_step}",
		])
		current_step_info = self.get_current_step_info()
		if current_step_info:
			if current_step_info.get("title"):
				parts.append(f"Current Step Title:{current_step_info['title']}")
			if current_step_info.get("objective"):
				parts.append(f"Current Step Objective:{current_step_info['objective']}")
			if current_step_info.get("done_when"):
				parts.append(f"Current Step Done When:{json.dumps(current_step_info['done_when'], ensure_ascii=False)}")
		return "\n".join(parts)

class MCPSourceEvent(Event):
    event_type = "MCP Source"
    
    def __init__(self, step, tools: List[dict]):
        super().__init__('MCP Source')
        self.step = step
        self.tools = tools
        
    def to_str(self):
        if not self.tools:
            return "No relevant MCP tools found."
            
        output = "Found relevant MCP Tools:\n"
        for i, tool in enumerate(self.tools, 1):
            server_name = tool.get('server_name')
            name = tool.get('tool_name')
            desc = tool.get('description', 'No description')
            reason = tool.get('reason', '')
            params = json.dumps(tool.get('parameters', {}), indent=2)
            
            output += f"{i}. {name} (Server: {server_name})\n"
            output += f"   Description: {desc}\n"
            output += f"   Reason for selection: {reason}\n"
            output += f"   Parameters: {params}\n"
            output += f"   Usage: Use tool 'mcp_call' with arguments: {{'server_name': '{server_name}', 'tool_name': '{name}', 'arguments': {{...}}}}\n\n"
            
        return output

class MessageEvent(Event):
	def __init__(self, content):
		super().__init__('Message')
		self.content = content

	def to_str(self):
		return self.content

class EventStore(ABC):
	@abstractmethod
	def save_event(self, event: Event, idx: int): pass
	@abstractmethod
	def update_event(self, event: Event, idx: int): pass

class AsyncEventStore(ABC):
	@abstractmethod
	async def save_event(self, event: Event, idx: int): pass
	@abstractmethod
	async def update_event(self, event: Event, idx: int): pass

class EventStream:
	def __init__(self):
		self._event_list = []
		self._latest_plan_idx = -1
		self._latest_action_idx = -1
		self._latest_observation_idx = -1
		self._stores: List[Union[EventStore, AsyncEventStore]] = []

	def mount(self, store: Union[EventStore, AsyncEventStore]):
		self._stores.append(store)

	def _notify_stores_sync(self, event: Event, idx: int):
		for store in self._stores:
			if isinstance(store, EventStore):
				store.save_event(event, idx)

	async def _notify_stores_async(self, event: Event, idx: int):
		# First call sync stores
		self._notify_stores_sync(event, idx)
		# Then call async stores
		for store in self._stores:
			if isinstance(store, AsyncEventStore):
				await store.save_event(event, idx)

	def _notify_update_sync(self, event: Event, idx: int):
		for store in self._stores:
			if isinstance(store, EventStore):
				store.update_event(event, idx)

	async def _notify_update_async(self, event: Event, idx: int):
		self._notify_update_sync(event, idx)
		for store in self._stores:
			if isinstance(store, AsyncEventStore):
				await store.update_event(event, idx)

	def add_action_event(self, step: str, tool_name: str, parameters: dict):
		self._latest_action_idx = len(self._event_list)
		event = ActionEvent(step, tool_name, parameters)
		self._event_list.append(event)
		self._notify_stores_sync(event, self._latest_action_idx)

	async def add_action_event_async(self, step: str, tool_name: str, parameters: dict):
		idx = len(self._event_list)
		self._latest_action_idx = idx
		event = ActionEvent(step, tool_name, parameters)
		self._event_list.append(event)
		await self._notify_stores_async(event, idx)

	def add_observation_event(self, step: str, action_id: int, content):
		self._latest_observation_idx = len(self._event_list)
		event = ObservationEvent(step, action_id, content)
		self._event_list.append(event)
		self._notify_stores_sync(event, self._latest_observation_idx)

	async def add_observation_event_async(self, step: str, action_id: int, content):
		idx = len(self._event_list)
		self._latest_observation_idx = idx
		event = ObservationEvent(step, action_id, content)
		self._event_list.append(event)
		await self._notify_stores_async(event, idx)

	def add_plan_event(
		self,
		progress_summary: str,
		current_step: str,
		replan_reason: str = "",
		steps: Optional[List[dict[str, Any]]] = None,
	):
		self._latest_plan_idx = len(self._event_list)
		event = PlanEvent(
			progress_summary,
			current_step,
			replan_reason=replan_reason,
			steps=steps,
		)
		self._event_list.append(event)
		self._notify_stores_sync(event, self._latest_plan_idx)

	async def add_plan_event_async(
		self,
		progress_summary: str,
		current_step: str,
		replan_reason: str = "",
		steps: Optional[List[dict[str, Any]]] = None,
	):
		idx = len(self._event_list)
		self._latest_plan_idx = idx
		event = PlanEvent(
			progress_summary,
			current_step,
			replan_reason=replan_reason,
			steps=steps,
		)
		self._event_list.append(event)
		await self._notify_stores_async(event, idx)

	async def add_mcp_source_event_async(self, step: str, tools: List[dict]):
		idx = len(self._event_list)
		event = MCPSourceEvent(step, tools)
		self._event_list.append(event)
		await self._notify_stores_async(event, idx)

	def add_message_event(self, content:str):
		idx = len(self._event_list)
		event = MessageEvent(content)
		self._event_list.append(event)
		self._notify_stores_sync(event, idx)

	async def add_message_event_async(self, content:str):
		idx = len(self._event_list)
		event = MessageEvent(content)
		self._event_list.append(event)
		await self._notify_stores_async(event, idx)

	def add_other_event(self, event_type: str, content: str, step: str | None = None):
		idx = len(self._event_list)
		event = CommonEvent(event_type, content, step)
		self._event_list.append(event)
		self._notify_stores_sync(event, idx)

	async def add_other_event_async(self, event_type: str, content: str, step: str | None = None):
		idx = len(self._event_list)
		event = CommonEvent(event_type, content, step)
		self._event_list.append(event)
		await self._notify_stores_async(event, idx)
		
	def event_to_str(self, event: Event) -> str:
		return f"<{event.type} timestamp=\"{event.timestamp}\">{event.to_str()}</{event.type}>"

	def get_all_event(self, start=None, end=None) -> list[Event]:
		if start is None and end is None:
			return self._event_list
		if start is not None and end is None:
			return self._event_list[start:]
		if start is None and end is not None:
			return self._event_list[:end+1]
		return self._event_list[start:end+1]

	def get_all_event_str(self, start=None, end=None) -> str:
		res = ""
		event_list = self.get_all_event(start, end)
		for idx, event in enumerate(event_list):
			# res += self.event_to_str(event)+"------\n"
			res += self.event_to_str(event)+"\n"
		return res

	def get_latest_plan_idx(self) -> int:
		return self._latest_plan_idx

	def get_latest_plan(self) -> PlanEvent | None:
		if self._latest_plan_idx==-1:
			return None
		return self._event_list[self._latest_plan_idx]

	def get_latest_action_idx(self) -> int:
		return self._latest_action_idx

	def get_latest_action(self) -> ActionEvent | None:
		if self._latest_action_idx==-1:
			return None
		return self._event_list[self._latest_action_idx]
	
	def get_latest_observation_idx(self) -> int:
		return self._latest_observation_idx
	
	def get_latest_observation(self) -> ObservationEvent | None:
		if self._latest_observation_idx==-1:
			return None
		return self._event_list[self._latest_observation_idx]
	
	def replace_event(self, idx, new_event: Event):
		self._event_list[idx] = new_event
		self._notify_update_sync(new_event, idx)

	async def replace_event_async(self, idx, new_event: Event):
		self._event_list[idx] = new_event
		await self._notify_update_async(new_event, idx)
