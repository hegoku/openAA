from typing import List, Optional, Tuple
from langchain_core.language_models.chat_models import BaseChatModel
from callbacks import BaseNodeLogger
from event_stream import EventStream, ActionEvent, ObservationEvent
from .base import CompressionStrategy
from .config import CompressionConfig

class CompressionManager:
    def __init__(self, strategies: List[CompressionStrategy], config: CompressionConfig, model: BaseChatModel):
        self.strategies = strategies
        self.config = config
        self.model = model

    async def compress(self, stream: EventStream, thread_id: str, logger: Optional[BaseNodeLogger] = None) -> bool:
        event_logs = stream.get_all_event_str()
        current_tokens = self.model.get_num_tokens(event_logs)

        if current_tokens <= self.config.global_threshold_tokens:
            return False

        if logger:
            logger.on_compression_start(thread_id)

        observation_idx, compress_token, strategy_name = await self._compress_observation(stream)

        if observation_idx is not None:
            if logger:
                logger.on_compression_end(thread_id, observation_idx, compress_token, strategy_name)
            return True

        return False

    async def _compress_observation(self, stream: EventStream) -> Tuple[Optional[int], Optional[int], Optional[str]]:
        events = stream.get_all_event()

        # We iterate through events to find compressable observations
        for idx, event in enumerate(events):
            if not isinstance(event, ObservationEvent):
                continue
            if getattr(event, 'is_compression', False):
                continue

            # Check if associated action exists
            if event.action_id < len(events):
                action_event = events[event.action_id]
                if isinstance(action_event, ActionEvent):
                    # Find a strategy that can handle this tool
                    for strategy in self.strategies:
                        if strategy.can_handle(action_event.tool_name):
                            # Try to compress
                            # result is (idx, tokens) or (None, 0)
                            obs_idx, tokens = await strategy.compress(stream, idx)
                            if obs_idx is not None:
                                return obs_idx, tokens, strategy.name

        return None, None, None
