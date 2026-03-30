import json
import asyncio
from typing import Any, Optional
from collections import defaultdict
from langchain_core.runnables import RunnableConfig
from langchain_core.callbacks import BaseCallbackManager

from callbacks import BaseNodeLogger

class FeedbackManager:
	def __init__(self):
		self._buffer = defaultdict(list)
		self._lock = asyncio.Lock()

	async def add_feedback(self, thread_id: str, content: str):
		async with self._lock:
			self._buffer[thread_id].append(content)

	async def get_and_clear(self, thread_id: str):
		async with self._lock:
			messages = self._buffer[thread_id]
			self._buffer[thread_id] = []
			return messages

global_feedback_manager = FeedbackManager()

def load_prompt(file_path: str) -> str:
	with open(file_path, 'r', encoding='utf-8') as file:
		prompt = file.read()

	return prompt

def load_json_schema(file_path: str) -> dict:
	schema = {}
	with open(file_path, 'r') as file:
		schema = file.read()
		schema = json.loads(schema)
	return schema

def get_thread_id(config: RunnableConfig) -> str:
	thread_id = config.get("configurable", {}).get("thread_id")
	if not thread_id:
		raise Exception('thread_id not provided')
	return thread_id

def get_node_logger(config: RunnableConfig) -> Optional[BaseNodeLogger]:
	callbacks = config.get("callbacks")
	if not callbacks:
		return None

	if isinstance(callbacks, list):
		handlers = callbacks
	elif isinstance(callbacks, BaseCallbackManager):
		handlers = callbacks.handlers
	else:
		return None

	for cb in handlers:
		if isinstance(cb, BaseNodeLogger):
			return cb
	return None


def extract_model_output(response: Any) -> tuple[str, str]:
	content = getattr(response, "content", "")
	model_output = ""
	internal_think = ""

	if isinstance(content, str):
		model_output = content
	elif isinstance(content, list):
		for content_part in content:
			if not isinstance(content_part, dict):
				continue
			if content_part.get("type") == "text":
				model_output += content_part.get("text", "")
			elif content_part.get("type") == "thinking":
				internal_think += content_part.get("thinking", "")

	return model_output, internal_think
