from typing import Any, Dict, List, Optional
import json
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import BaseMessage, SystemMessage, HumanMessage

class TokenTracker:
    def __init__(self, model: BaseChatModel):
        self.model = model

    def count(self, text: str) -> int:
        return self.model.get_num_tokens(text)

    def count_json(self, data: Any) -> int:
        return self.count(json.dumps(data, separators=(',', ':')))

class ContextManager:
    def __init__(self, model: BaseChatModel):
        self.tracker = TokenTracker(model)
        self.parts: Dict[str, Any] = {
            "system_template": "",
            "skills": "",
            "tools": [],
            "events": "",
        }
        self.usage: Dict[str, int] = {
            "system": 0,
            "skills": 0,
            "tools": 0,
            "events": 0,
            "total": 0
        }
        self._cached_system_tokens = 0
        self._cached_tool_tokens = 0
        self._cached_skill_tokens = 0

    def set_system_template(self, template: str):
        if template != self.parts["system_template"]:
            self.parts["system_template"] = template
            self._cached_system_tokens = self.tracker.count(template)
            self.usage["system"] = self._cached_system_tokens

    def set_skills(self, skills_xml: str):
        if skills_xml != self.parts["skills"]:
            self.parts["skills"] = skills_xml
            self._cached_skill_tokens = self.tracker.count(skills_xml)
            self.usage["skills"] = self._cached_skill_tokens

    def set_tools(self, tools: List[Dict]):
        # Tools are passed as a list of dicts. We minify them here.
        tools_str = json.dumps(tools, separators=(',', ':'))
        if tools != self.parts["tools"]: # Deep comparison or optimize check
            self.parts["tools"] = tools
            self._cached_tool_tokens = self.tracker.count(tools_str)
            self.usage["tools"] = self._cached_tool_tokens

    def set_event_stream(self, event_logs: str):
        self.parts["events"] = event_logs
        # Events change every turn, no caching needed
        self.usage["events"] = self.tracker.count(event_logs)

    def build_context(self) -> List[BaseMessage]:
        """
        Constructs the messages and calculates token usage.
        """
        system_text = self.parts["system_template"]
        skills_text = self.parts["skills"]
        tools_data = self.parts["tools"] # List[Dict]
        events_text = self.parts["events"]

        # Recalculate usage from cached values
        self.usage["system"] = self._cached_system_tokens
        self.usage["skills"] = self._cached_skill_tokens
        self.usage["tools"] = self._cached_tool_tokens
        # self.usage["events"] is already set in set_event_stream

        # Construct System Prompt (Injecting Skills/Tools)
        final_system_prompt = system_text

        if "{{available_skills}}" in final_system_prompt:
            final_system_prompt = final_system_prompt.replace("{{available_skills}}", skills_text)

        if "{{available_tools}}" in final_system_prompt:
             # Convert tools to minified string representation for injection if needed
             tools_str = json.dumps(tools_data, separators=(',', ':'))
             final_system_prompt = final_system_prompt.replace("{{available_tools}}", tools_str)

        # Construct Messages
        messages = [
            SystemMessage(content=final_system_prompt),
            HumanMessage(content=f"Event Stream:\n{events_text}")
        ]

        # Update Total
        self.usage["total"] = sum(v for k, v in self.usage.items() if k != "total")

        return messages

    def get_usage_stats(self) -> Dict[str, int]:
        return self.usage
