from abc import ABC, abstractmethod
from typing import Tuple, Optional
from event_stream import EventStream, ObservationEvent, ActionEvent

class CompressionStrategy(ABC):
    @property
    def name(self) -> str:
        """Returns the name of the strategy."""
        return self.__class__.__name__

    @abstractmethod
    def can_handle(self, tool_name: str) -> bool:
        """Determines if this strategy can handle the given tool."""
        pass

    @abstractmethod
    async def compress(self, stream: EventStream, observation_idx: int) -> Tuple[Optional[int], int]:
        """
        Compresses the observation event.

        Args:
            stream: The event stream.
            observation_idx: The index of the observation event to compress.

        Returns:
            Tuple[Optional[int], int]: (observation_idx, compressed_tokens)
            If compression failed or was not needed, observation_idx will be None.
        """
        pass
