import os
from typing import Literal, Any, Union
from dotenv import load_dotenv
from tavily import TavilyClient
from ..interfaces import WebBackend

class TavilyBackend(WebBackend):
	def __init__(self, api_key: str = None, search_count: int = 20, search_return_content: Union[bool, Literal["markdown", "text"]] = False):
		if api_key is None:
			load_dotenv()
			api_key = os.getenv('TAVILY_API_KEY')
		self._client = TavilyClient(api_key=api_key)

		self.search_count = search_count
		self.search_return_content = search_return_content

	def web_search(self, query: str, topic: str = "general", date_range: str = None) -> str:
		time_range = None
		if date_range == 'past_day':
			time_range = 'day'
		elif date_range == 'past_week':
			time_range = 'week'
		elif date_range == 'past_month':
			time_range = 'month'
		elif date_range == 'past_year':
			time_range = 'year'

		response = self._client.search(
			query=query,
			include_answer='advanced',
			search_depth='basic',
			max_results=self.search_count,
			time_range=time_range,
			include_images=False,
			include_usage=True,
			include_raw_content=self.search_return_content,
			topic=topic
		)

		res = []
		for r in response['results']:
			res.append(f"- title: {r['title']}\n  - url: {r['url']}")

		if len(res) == 0:
			return f"{len(res)} results are found for the query: `{query}`"

		return f"{len(res)} results are found for the query: `{query}`. Here are their titles, urls:\n" + "\n".join(res)

	def web_fetch(self, url: str) -> str:
		response = self._client.extract(url, include_usage=True)

		if len(response['results'])>0:
			return response['results'][0]['raw_content']
		else:
			return f"Cannot fetch web: {url}"


