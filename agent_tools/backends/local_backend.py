import os
import re
import asyncio
import shlex
from pathlib import Path
from typing import Optional
from ..interfaces import FileSystemBackend, ShellBackend

class LocalFileSystemBackend(FileSystemBackend, ShellBackend):
    def __init__(self, root_dir: str = "./", strict_read: bool = True):
        self.root_dir = Path(root_dir).resolve()
        self.strict_read = strict_read
        if not self.root_dir.exists():
            raise Exception(f"Root dir {self.root_dir} does not exist")

    def _resolve_path(self, file_path: str, strict: bool = True) -> Path:
        """
        Securely resolve a file path.
        If strict is True, ensures path is within root_dir.
        If strict is False, allows access to any path (but still resolves relative paths against root_dir).
        """
        target_path = Path(file_path)

        # Handle absolute paths
        if target_path.is_absolute():
            # If strict, try to ensure it's within root_dir
            if strict:
                try:
                    target_path = target_path.relative_to(self.root_dir)
                    # It's inside, so we can just use the absolute path resolved via root_dir
                    final_path = (self.root_dir / target_path).resolve()
                except ValueError:
                    # It's outside. In strict mode, we might want to jail it (treat as relative)
                    # OR raise error. The previous implementation jailed it.
                    # "This effectively jails /etc/passwd to {root_dir}/etc/passwd"
                    target_path = Path(str(target_path).lstrip('/'))
                    final_path = (self.root_dir / target_path).resolve()
            else:
                # Not strict: Just use the absolute path
                return target_path.resolve()
        else:
            # Relative path: always resolve against root_dir
            final_path = (self.root_dir / target_path).resolve()

        # Security check: Ensure final path is inside root_dir if strict mode is on
        if strict and not str(final_path).startswith(str(self.root_dir)):
             raise ValueError(f"Security Error: Access to path '{file_path}' denied. Must be within '{self.root_dir}'")

        return final_path

    async def file_read(self, file: str, start_line: Optional[int] = None, end_line: Optional[int] = None) -> str:
        def _read():
            try:
                # Use strict_read setting for reading
                path = self._resolve_path(file, strict=self.strict_read)
                if not path.exists():
                    return f"Error: File `{file}` does not exist."
                if not path.is_file():
                    return f"Error: `{file}` is not a file."

                with open(path, 'r', encoding='utf-8', errors='replace') as f:
                    lines = f.readlines()

                total_lines = len(lines)
                start = start_line if start_line is not None else 0
                end = end_line if end_line is not None else total_lines

                # Validate range
                if start < 0: start = 0
                if end > total_lines: end = total_lines

                if start >= total_lines:
                    return "" # Empty result if start is beyond EOF

                content = "".join(lines[start:end])
                return f"Below is content of file `{file}`:\n{content}"
            except Exception as e:
                return f"Error reading file `{file}`: {str(e)}"

        return await asyncio.to_thread(_read)

    async def file_write(self, file: str, content: str, append: bool = False, leading_newline: bool = False, trailing_newline: bool = False) -> str:
        def _write():
            try:
                # Always use strict=True for writing to prevent escaping sandbox
                path = self._resolve_path(file, strict=True)

                # Check if parent directory exists
                if not path.parent.exists():
                    return f"Error: Parent directory `{path.parent}` does not exist. Please create it first."

                mode = 'a' if append else 'w'

                final_content = content
                if leading_newline:
                    final_content = "\n" + final_content
                if trailing_newline:
                    final_content = final_content + "\n"

                with open(path, mode, encoding='utf-8') as f:
                    f.write(final_content)

                action = "append" if append else "write"
                return f"Following content {action} to `{file}`:\n{content}"
            except Exception as e:
                return f"Error writing to file `{file}`: {str(e)}"

        return await asyncio.to_thread(_write)

    async def file_str_replace(self, file: str, old_str: str, new_str: str) -> str:
        def _replace():
            try:
                # Write operation -> strict=True
                path = self._resolve_path(file, strict=True)
                if not path.exists():
                    return f"Error: File `{file}` does not exist."

                with open(path, 'r', encoding='utf-8') as f:
                    content = f.read()

                if old_str not in content:
                    return f"Error: String `{old_str}` not found in `{file}`."

                new_content = content.replace(old_str, new_str)

                with open(path, 'w', encoding='utf-8') as f:
                    f.write(new_content)

                return f"`{old_str}` is replaced with `{new_str}` in file `{file}`"
            except Exception as e:
                return f"Error replacing string in `{file}`: {str(e)}"

        return await asyncio.to_thread(_replace)

    async def file_find_in_content(self, file: str, regex: str) -> str:
        def _find():
            try:
                # Read operation -> use strict_read
                path = self._resolve_path(file, strict=self.strict_read)
                if not path.exists():
                    return f"Error: File `{file}` does not exist."

                matches = []
                pattern = re.compile(regex)

                with open(path, 'r', encoding='utf-8', errors='replace') as f:
                    for line_num, line in enumerate(f, 1):
                        if pattern.search(line):
                            matches.append(f"Line: {line_num}, Content: {line.strip()}")

                if not matches:
                    return f"There is no content match regex `{regex}` in file `{file}`"

                return f"Content found by regex `{regex}` in file `{file}`:\n" + "\n".join(matches)
            except re.error as e:
                return f"Error: Invalid regex pattern `{regex}`: {str(e)}"
            except Exception as e:
                return f"Error searching content in `{file}`: {str(e)}"

        return await asyncio.to_thread(_find)

    async def file_find_by_name(self, path: str, glob: str) -> str:
        def _find_name():
            try:
                # Read operation -> use strict_read
                search_root = self._resolve_path(path, strict=self.strict_read)
                if not search_root.is_dir():
                    return f"Error: `{path}` is not a valid directory."

                found_files = []
                # rglob is recursive glob
                for p in search_root.rglob(glob):
                    if p.is_file():
                        # Return path relative to the search root for clarity, or keep it relative to agent root
                        # If strict_read is False, returning relative to root_dir might be weird if file is outside.
                        # Let's return absolute paths if outside, or relative if inside.
                        try:
                            rel_path = p.relative_to(self.root_dir)
                            found_files.append(str(rel_path))
                        except ValueError:
                            found_files.append(str(p))

                if not found_files:
                    return f"No files found by pattern `{glob}` in directory `{path}`"

                return f"Files found by glob syntax wildcards `{glob}` in directory `{path}`:\n" + "\n".join(found_files)
            except Exception as e:
                return f"Error finding files in `{path}`: {str(e)}"

        return await asyncio.to_thread(_find_name)

    async def shell_exec(self, id: str, exec_dir: str, command: str) -> str:
        """
        Execute a shell command locally in the specified directory.
        """
        try:
            # Shell exec is risky. We apply strictness based on whether it effectively "writes" or "reads"?
            # Hard to say. But 'exec_dir' implies where we run.
            # If strict_read is False, maybe we allow running in any dir?
            # Let's align it with strict_read: if we can read anywhere, we can probably exec anywhere.
            # But writing is always strict? Shell commands can write anywhere.
            # IMPOSSIBLE to sandbox shell commands purely by checking exec_dir.
            # So we just control the CWD.

            if os.path.isabs(exec_dir):
                if self.strict_read:
                    # Enforce sandbox on CWD
                    try:
                        working_path = self._resolve_path(exec_dir, strict=True)
                    except ValueError:
                        # Fallback to jail behavior from _resolve_path logic if needed,
                        # or just fail. _resolve_path(strict=True) raises error if outside.
                        # So we catch and handle?
                        # Actually _resolve_path with strict=True ALREADY handles the logic:
                        # it tries to make it relative, if fails -> strips root (jail).
                        # Wait, my updated _resolve_path raises ValueError if strict=True and outside.
                        # So we need to use that.
                        working_path = self._resolve_path(exec_dir, strict=True)
                else:
                    # Allow anywhere
                    working_path = Path(exec_dir).resolve()
            else:
                working_path = self._resolve_path(exec_dir, strict=True) # Always relative to root

            if not working_path.exists():
                return f"Error: Working directory `{working_path}` does not exist."

            # 2. Execute Command using asyncio.create_subprocess_shell
            process = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(working_path),
                env=os.environ.copy() # Pass current env or filter it if needed
            )

            stdout, stderr = await process.communicate()
            exit_code = process.returncode

            output = stdout.decode('utf-8', errors='replace')
            error_output = stderr.decode('utf-8', errors='replace')

            # Combine stdout and stderr for the result
            full_output = output
            if error_output:
                full_output += f"\nSTDERR:\n{error_output}"

            return f"Shell command `{command}` executed in dir `{working_path}`, exit code is `{exit_code}`. Here is the output:\n{full_output}"

        except Exception as e:
            return f"Error executing shell command: {str(e)}"
