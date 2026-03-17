from abc import ABC, abstractmethod
from typing import Optional, Dict, Any, List

class FileSystemBackend(ABC):
    @abstractmethod
    def file_read(self, file: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
        pass

    @abstractmethod
    def file_write(self, file: str, content: str, append: bool = False, leading_newline: bool = False, trailing_newline: bool = False) -> str:
        pass

    @abstractmethod
    def file_str_replace(self, file: str, old_str: str, new_str: str) -> str:
        pass

    @abstractmethod
    def file_find_in_content(self, file: str, regex: str) -> str:
        pass

    @abstractmethod
    def file_find_by_name(self, path: str, glob: str) -> str:
        pass

class ShellBackend(ABC):
    @abstractmethod
    def shell_exec(self, id: str, exec_dir: str, command: str) -> Any:
        pass

class WebBackend(ABC):
    @abstractmethod
    def web_search(self, query: str, topic: str = "general", date_range: str = None) -> str:
        pass

    @abstractmethod
    def web_fetch(self, url: str) -> str:
        pass

# You can also create a composite interface if needed
class AgentRuntimeBackend(FileSystemBackend, ShellBackend, WebBackend):
    pass
