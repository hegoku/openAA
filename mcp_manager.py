import json
import os
import asyncio
import base64
from typing import Dict, Any, List, Optional
from contextlib import AsyncExitStack

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from mcp.client.sse import sse_client
from mcp.client.streamable_http import streamable_http_client

class MCPManager:
    def __init__(self, config_path: str = "mcp_config.json"):
        self.config_path = config_path
        self.servers = {}
        self.sessions: Dict[str, ClientSession] = {}
        self.exit_stack = AsyncExitStack()
        # tools now stores raw tool info: {server: str, tool: Tool}
        self.tools = []

    async def initialize(self):
        """Load config and connect to all servers."""
        self.load_config()
        await self.connect_all()

    def load_config(self):
        if not os.path.exists(self.config_path):
            # Create default if not exists
            default_config = {"mcpServers": {}}
            with open(self.config_path, 'w') as f:
                json.dump(default_config, f, indent=2)
            self.servers = {}
            return
        
        with open(self.config_path, 'r') as f:
            try:
                config = json.load(f)
                self.servers = config.get("mcpServers", {})
            except json.JSONDecodeError:
                print(f"Error decoding MCP config at {self.config_path}")
                self.servers = {}

    async def connect_all(self):
        for name, config in self.servers.items():
            await self.connect(name, config)

    async def connect(self, name: str, config: Dict[str, Any]):
        try:
            transport_type = config.get("type", "stdio") # Default to stdio for backward compatibility

            if transport_type == "stdio":
                await self._connect_stdio(name, config)
            elif transport_type == "sse":
                await self._connect_sse(name, config)
            elif transport_type in ["http", "https"]:
                await self._connect_http(name, config)
            else:
                print(f"Unknown transport type '{transport_type}' for server '{name}'")

        except Exception as e:
            print(f"Failed to connect to MCP server '{name}': {e}")

    async def _connect_http(self, name: str, config: Dict[str, Any]):
        url = config.get("url")
        if not url:
            print(f"Missing 'url' for HTTP server '{name}'")
            return
            
        headers = config.get("headers", {})
        
        # Support optional Auth helpers if provided
        auth_obj = None
        auth = config.get("auth")
        if auth and isinstance(auth, dict):
             auth_type = auth.get("type")
             if auth_type == "bearer":
                 token = auth.get("token")
                 if token:
                     headers["Authorization"] = f"Bearer {token}"
             elif auth_type == "basic":
                  username = auth.get("username", "")
                  password = auth.get("password", "")
                  auth_obj = (username, password)
             elif auth_type == "apikey":
                 key = auth.get("key", "Authorization")
                 value = auth.get("value")
                 if value:
                     headers[key] = value

        # Ensure User-Agent is present
        if "User-Agent" not in headers:
            headers["User-Agent"] = "mcp-client/1.0"

        # Create custom httpx client with headers
        http_client = httpx.AsyncClient(headers=headers, auth=auth_obj, timeout=60.0)
        
        # We need to ensure http_client is closed properly, ideally by entering its context
        # but streamable_http_client takes an instance.
        # We can add it to exit_stack to be closed on exit.
        await self.exit_stack.enter_async_context(http_client)

        # streamable_http_client yields (read, write, get_session_id)
        transport = await self.exit_stack.enter_async_context(streamable_http_client(url=url, http_client=http_client))
        read, write, _ = transport
        session = await self.exit_stack.enter_async_context(ClientSession(read, write))
        
        await session.initialize()
        self.sessions[name] = session
        print(f"Connected to MCP server (Streamable HTTP): {name}")
        await self._fetch_tools(name, session)

    async def _connect_stdio(self, name: str, config: Dict[str, Any]):
        command = config.get("command")
        if not command:
            print(f"Missing 'command' for stdio server '{name}'")
            return
            
        args = config.get("args", [])
        env = config.get("env", {})
        
        # Merge with current environment
        current_env = os.environ.copy()
        current_env.update(env)

        server_params = StdioServerParameters(
            command=command,
            args=args,
            env=current_env
        )

        transport = await self.exit_stack.enter_async_context(stdio_client(server_params))
        read, write = transport
        session = await self.exit_stack.enter_async_context(ClientSession(read, write))
        
        await session.initialize()
        self.sessions[name] = session
        print(f"Connected to MCP server (stdio): {name}")
        await self._fetch_tools(name, session)

    async def _connect_sse(self, name: str, config: Dict[str, Any]):
        url = config.get("url")
        if not url:
            print(f"Missing 'url' for SSE server '{name}'")
            return
            
        headers = config.get("headers", {})
        
        # sse_client might require different params depending on version, 
        # but typically it takes url and headers
        # Note: checking mcp implementation, sse_client context manager yields (read, write)
        
        transport = await self.exit_stack.enter_async_context(sse_client(url=url, headers=headers))
        read, write = transport
        session = await self.exit_stack.enter_async_context(ClientSession(read, write))
        
        await session.initialize()
        self.sessions[name] = session
        print(f"Connected to MCP server (SSE): {name}")
        await self._fetch_tools(name, session)

    async def _fetch_tools(self, server_name: str, session: ClientSession):
        result = await session.list_tools()
        for tool in result.tools:
            self.tools.append({
                "server": server_name,
                "name": tool.name,
                "description": tool.description,
                "parameters": tool.inputSchema
            })

    async def cleanup(self):
        await self.exit_stack.aclose()

    def get_all_tools(self) -> List[Dict[str, Any]]:
        """Return all available tools with their server association."""
        return self.tools

    async def execute_tool(self, server_name: str, tool_name: str, arguments: Dict[str, Any]):
        session = self.sessions.get(server_name)
        if not session:
            raise ValueError(f"Session for server {server_name} not found")

        # Verify tool exists on this server (optional but good for safety)
        # We skip strict verification for performance, assuming the caller knows what they are doing
        # or relying on MCP server error

        result = await session.call_tool(tool_name, arguments)
        
        # result is a CallToolResult
        # We need to format it to string/text for the agent
        output_text = []
        if result.content:
            for content in result.content:
                if content.type == 'text':
                    output_text.append(content.text)
                elif content.type == 'image':
                    output_text.append(f"[Image: {content.mimeType}]")
                elif content.type == 'resource':
                    # Handle embedded resource contents
                    resource = content.resource
                    if hasattr(resource, 'text'):
                        output_text.append(f"File Content ({resource.uri}):\n{resource.text}")
                    elif hasattr(resource, 'blob'):
                         try:
                             # blob is typically a base64 string in Python SDK
                             decoded = base64.b64decode(resource.blob).decode('utf-8')
                             output_text.append(f"File Content ({resource.uri}):\n{decoded}")
                         except Exception:
                             output_text.append(f"[Binary Resource: {resource.uri} (Size: {len(resource.blob)} bytes)]")
                    else:
                        output_text.append(f"[Resource: {resource.uri}]")
        
        final_output = "\n".join(output_text)
        if result.isError:
            return f"Error executing tool {tool_name}: {final_output}"
        
        return final_output
