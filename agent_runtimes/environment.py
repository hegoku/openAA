from abc import ABC, abstractmethod

class RuntimeEnvironment(ABC):
    """
    Abstracts the underlying environment where the agent operates.
    Used by system components (Compression, Logging) to perform
    infrastructure tasks that are not exposed as tools to the agent.
    """

    @abstractmethod
    def write_file(self, path: str, content: str) -> None:
        """Writes content to a file, creating parent directories if needed."""
        pass

    @abstractmethod
    def read_file(self, path: str) -> str:
        """Reads content from a file."""
        pass

    @abstractmethod
    def exists(self, path: str) -> bool:
        """Checks if a path exists."""
        pass

    @abstractmethod
    def join_path(self, *paths: str) -> str:
        """Joins path components using the environment's separator (e.g. '/' or '\\')."""
        pass
