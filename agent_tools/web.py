from typing import Optional, Any
import inspect
from .base import BaseTool, ToolResult
from .interfaces import WebBackend

class WebSearchTool(BaseTool):
    def __init__(self, backend: WebBackend):
        self.name = "web_search"
        self.description = "Search web pages using search engine. Use for obtaining latest information or finding references."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query in Google search style, using 3-5 keywords."
                },
                "topic": {
                    "type": "string",
                    "description": "The category of the search. news is useful for retrieving real-time updates. general is for broader searches.",
                    "enum": ["general", "news", "finance"]
                },
                "date_range": {
                    "type": "string",
                    "enum": ["all", "past_day", "past_week", "past_month", "past_year"],
                    "description": "(Optional) Time range filter for search results."
                }
            },
            "required": ["query"]
        }
        self.backend = backend

    async def execute(self, query: str, topic: str = "general", date_range: str = None) -> ToolResult:
        result = self.backend.web_search(query, topic, date_range)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(str(result))

class WebFetchTool(BaseTool):
    def __init__(self, backend: WebBackend):
        self.name = "web_fetch"
        self.description = "Fetch web page. Use for obtaining infomartion from url."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "url of the web page"
                }
            },
            "required": ["url"]
        }
        self.backend = backend

    async def execute(self, url: str) -> ToolResult:
        result = self.backend.web_fetch(url)
        if inspect.isawaitable(result):
            result = await result
        return ToolResult.text(str(result))
