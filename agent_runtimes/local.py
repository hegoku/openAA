import os
from .environment import RuntimeEnvironment

class LocalRuntime(RuntimeEnvironment):
    """
    Implementation of RuntimeEnvironment for the local machine.
    """

    def __init__(self, root_dir: str = "./"):
        self.root_dir = os.path.abspath(root_dir)

    def _resolve(self, path: str) -> str:
        if os.path.isabs(path):
            return path
        return os.path.join(self.root_dir, path)

    def write_file(self, path: str, content: str) -> None:
        full_path = self._resolve(path)
        os.makedirs(os.path.dirname(full_path), exist_ok=True)
        with open(full_path, 'w', encoding='utf-8') as f:
            f.write(content)

    def read_file(self, path: str) -> str:
        full_path = self._resolve(path)
        with open(full_path, 'r', encoding='utf-8') as f:
            return f.read()

    def exists(self, path: str) -> bool:
        full_path = self._resolve(path)
        return os.path.exists(full_path)

    def join_path(self, *paths: str) -> str:
        return os.path.join(*paths)
