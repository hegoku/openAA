import uuid
from typing import Optional, Tuple
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage

from event_stream import EventStream, ObservationEvent, ActionEvent
from .base import CompressionStrategy
from .config import CompressionConfig
from agent_runtimes.environment import RuntimeEnvironment

class BaseLLMStrategy(CompressionStrategy):
    """Base class for strategies that use LLM for summarization."""
    def __init__(self, model: BaseChatModel, config: CompressionConfig):
        self.model = model
        self.config = config
        self._system_prompt = None

    async def _get_system_prompt(self) -> str:
        if self._system_prompt is None:
            try:
                with open(self.config.prompt_template_path, 'r', encoding='utf-8') as file:
                    self._system_prompt = file.read()
            except Exception as e:
                raise RuntimeError(f"Failed to load compression prompt: {e}")
        return self._system_prompt

    async def summarize(self, content: str) -> str:
        lines = content.split('\n')
        numbered_lines = [f"{i+1} | {line}" for i, line in enumerate(lines)]
        content_with_lines = '\n'.join(numbered_lines)

        system_prompt = await self._get_system_prompt()

        input_messages = [
            SystemMessage(content=system_prompt),
            HumanMessage(content=f"Please summarize the following content:\n{content_with_lines}")
        ]

        response = await self.model.ainvoke(input_messages)
        return response.content

class LLMSummaryStrategy(BaseLLMStrategy):
    """Strategy for file_read and file_write: Summarize content in-place."""

    def can_handle(self, tool_name: str) -> bool:
        return tool_name in ["file_read", "file_write"]

    async def compress(self, stream: EventStream, observation_idx: int) -> Tuple[Optional[int], int]:
        observation_event = stream.get_all_event()[observation_idx]
        if not isinstance(observation_event, ObservationEvent):
             return None, 0

        action_event = stream.get_all_event()[observation_event.action_id]

        content = observation_event.content
        current_tokens = self.model.get_num_tokens(content)

        if current_tokens <= self.config.event_threshold_tokens:
            return None, 0

        summary = await self.summarize(content)

        file_path = action_event.parameters.get('file', 'unknown_file')
        new_content = f"[OFFLOADED TO {file_path}]:\n{summary}"

        new_event = ObservationEvent(
            step=observation_event.step,
            action_id=observation_event.action_id,
            content=new_content
        )
        new_event.is_compression = True
        new_event.history = observation_event

        await stream.replace_event_async(observation_idx, new_event)

        return observation_idx, current_tokens


class FileOffloadStrategy(CompressionStrategy):
    """Strategy for shell_exec: Save content to file."""

    def __init__(self, runtime: RuntimeEnvironment, config: CompressionConfig, token_counter_model: BaseChatModel):
        self.runtime = runtime
        self.config = config
        self.token_counter_model = token_counter_model

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == "shell_exec"

    def _generate_filename(self, ext='txt'):
        return str(uuid.uuid1().hex) + '.' + ext

    async def compress(self, stream: EventStream, observation_idx: int) -> Tuple[Optional[int], int]:
        observation_event = stream.get_all_event()[observation_idx]
        content = observation_event.to_str()

        current_tokens = self.token_counter_model.get_num_tokens(content)
        if current_tokens <= self.config.event_threshold_tokens:
            return None, 0

        file_name = self._generate_filename()
        relative_path = self.runtime.join_path(self.config.storage_path, file_name)

        self.runtime.write_file(relative_path, content)

        new_event = ObservationEvent(
            step=observation_event.step,
            action_id=observation_event.action_id,
            content=f"Result of Shell Exec saved to file: {relative_path}"
        )
        new_event.is_compression = True
        new_event.history = observation_event

        await stream.replace_event_async(observation_idx, new_event)

        return observation_idx, current_tokens


class HybridStrategy(BaseLLMStrategy):
    """Strategy for mcp_call: Save to file AND summarize."""

    def __init__(self, model: BaseChatModel, runtime: RuntimeEnvironment, config: CompressionConfig):
        super().__init__(model, config)
        self.runtime = runtime

    def can_handle(self, tool_name: str) -> bool:
        return tool_name == "mcp_call"

    def _generate_filename(self, ext='txt'):
        return str(uuid.uuid1().hex) + '.' + ext

    async def compress(self, stream: EventStream, observation_idx: int) -> Tuple[Optional[int], int]:
        observation_event = stream.get_all_event()[observation_idx]
        content = observation_event.to_str()

        current_tokens = self.model.get_num_tokens(content)
        if current_tokens <= self.config.event_threshold_tokens:
            return None, 0

        file_name = self._generate_filename()
        relative_path = self.runtime.join_path(self.config.storage_path, file_name)

        self.runtime.write_file(relative_path, content)

        summary = await self.summarize(content)

        new_event = ObservationEvent(
            step=observation_event.step,
            action_id=observation_event.action_id,
            content=f"[OFFLOADED TO {relative_path}]:\n{summary}"
        )
        new_event.is_compression = True
        new_event.history = observation_event

        await stream.replace_event_async(observation_idx, new_event)

        return observation_idx, current_tokens
