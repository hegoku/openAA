# MCP Configuration Guide

Opencode Agent supports the [Model Context Protocol (MCP)](https://modelcontextprotocol.io/introduction), allowing it to dynamically connect to external tools and data sources.

## How it Works

The agent uses a centralized configuration file `mcp_config.json` to manage MCP server connections.
At the beginning of each task, the agent's **MCP Selector** node analyzes your request and automatically selects relevant tools from the configured servers.

## Configuration

Create or edit `mcp_config.json` in the root directory.

### Basic Structure

```json
{
  "mcpServers": {
    "server-name": {
      "type": "stdio | sse | http | https",
      "command": "...",
      "args": [...],
      "env": {...},
      "url": "...",
      "headers": {...},
      "auth": {...}
    }
  }
}
```

### Connection Types

#### 1. Stdio (Local Process)
Use this for locally installed MCP servers (e.g., Node.js or Python scripts).

```json
"filesystem": {
  "type": "stdio",
  "command": "npx",
  "args": ["-y", "@modelcontextprotocol/server-filesystem", "/Users/me/Projects"],
  "env": {
    "NODE_ENV": "production"
  }
}
```

#### 2. SSE (Standard Server-Sent Events)
Use this for standard remote MCP servers.

```json
"remote-tools": {
  "type": "sse",
  "url": "http://localhost:8000/sse"
}
```

#### 3. HTTP / HTTPS (Streamable HTTP)
Use this for servers that support MCP over HTTP/HTTPS (like GitHub Copilot's MCP endpoint) or when you need specific HTTP client behaviors.

```json
"github-copilot": {
  "type": "https",
  "url": "https://api.githubcopilot.com/mcp/",
  "auth": {
    "type": "bearer",
    "token": "ghp_xxxxxxxxxxxx"
  },
  "headers": {
    "User-Agent": "mcp-client/1.0",
    "Accept": "text/event-stream"
  }
}
```

### Authentication

You can configure authentication using the `auth` field for HTTP/HTTPS/SSE connections.

**Bearer Token:**
```json
"auth": {
  "type": "bearer",
  "token": "your-token-here"
}
```

**Basic Auth:**
```json
"auth": {
  "type": "basic",
  "username": "admin",
  "password": "password123"
}
```

**API Key:**
```json
"auth": {
  "type": "apikey",
  "key": "X-API-Key",
  "value": "your-api-key"
}
```

## Usage

1.  **Configure**: Add your servers to `mcp_config.json`.
2.  **Start**: Run the agent (`python main.py` or `python tui.py`).

## Troubleshooting

*   **Connection Refused**: Check if the local command is correct or the remote URL is reachable.
*   **Tool Not Found**: Ensure the server is actually running and exposing tools. You can check the logs for "Connected to MCP server..." messages.
