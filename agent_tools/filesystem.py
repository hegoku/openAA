from typing import Optional
import inspect
from .base import BaseTool, ToolResult
from .interfaces import FileSystemBackend

class FileReadTool(BaseTool):
    def __init__(self, backend: FileSystemBackend):
        self.name = "file_read"
        self.description = "Read file content. Use for checking file contents, analyzing logs, or reading configuration files."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "file": {
                    "type": "string",
                    "description": "Absolute path of the file to read"
                },
                "start_line": {
                    "type": "integer",
                    "description": "(Optional) Starting line to read from, 0-based"
                },
                "end_line": {
                    "type": "integer",
                    "description": "(Optional) Ending line number (exclusive)"
                }
            },
            "required": ["file"]
        }
        self.backend = backend

    async def execute(self, file: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> ToolResult:
        result = self.backend.file_read(file, start_line, end_line)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(result)

class FileWriteTool(BaseTool):
    def __init__(self, backend: FileSystemBackend):
        self.name = "file_write"
        self.description = "Overwrite or append content to a file. Use for creating new files, appending content, or modifying existing files."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "file": {
                    "type": "string",
                    "description": "Absolute path of the file to write to"
                },
                "content": {
                    "type": "string",
                    "description": "Text content to write"
                },
                "append": {
                    "type": "boolean",
                    "description": "(Optional) Whether to use append mode"
                },
                "leading_newline": {
                    "type": "boolean",
                    "description": "(Optional) Whether to add a leading newline"
                },
                "trailing_newline": {
                    "type": "boolean",
                    "description": "(Optional) Whether to add a trailing newline"
                }
            },
            "required": ["file", "content"]
        }
        self.backend = backend

    async def execute(self, file: str, content: str, append: bool = False, leading_newline: bool = False, trailing_newline: bool = False) -> ToolResult:
        result = self.backend.file_write(file, content, append, leading_newline, trailing_newline)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(result)

class FileStrReplaceTool(BaseTool):
    def __init__(self, backend: FileSystemBackend):
        self.name = "file_str_replace"
        self.description = "Replace specified string in a file. Use for updating specific content in files or fixing errors in code."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "file": {
                    "type": "string",
                    "description": "Absolute path of the file to perform replacement on"
                },
                "old_str": {
                    "type": "string",
                    "description": "Original string to be replaced"
                },
                "new_str": {
                    "type": "string",
                    "description": "New string to replace with"
                }
            },
            "required": ["file", "old_str", "new_str"]
        }
        self.backend = backend

    async def execute(self, file: str, old_str: str, new_str: str) -> ToolResult:
        result = self.backend.file_str_replace(file, old_str, new_str)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(result)

class FileFindInContentTool(BaseTool):
    def __init__(self, backend: FileSystemBackend):
        self.name = "file_find_in_content"
        self.description = "Search for matching text within file content. Use for finding specific content or patterns in files."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "file": {
                    "type": "string",
                    "description": "Absolute path of the file to search within"
                },
                "regex": {
                    "type": "string",
                    "description": "Regular expression pattern to match"
                }
            },
            "required": ["file", "regex"]
        }
        self.backend = backend

    async def execute(self, file: str, regex: str) -> ToolResult:
        result = self.backend.file_find_in_content(file, regex)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(result)

class FileFindByNameTool(BaseTool):
    def __init__(self, backend: FileSystemBackend):
        self.name = "file_find_by_name"
        self.description = "Find files by name pattern in specified directory. Use for locating files with specific naming patterns."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "path": {
                    "type": "string",
                    "description": "Absolute path of directory to search"
                },
                "glob": {
                    "type": "string",
                    "description": "Filename pattern using glob syntax wildcards"
                }
            },
            "required": ["path", "glob"]
        }
        self.backend = backend

    async def execute(self, path: str, glob: str) -> ToolResult:
        result = self.backend.file_find_by_name(path, glob)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(result)
