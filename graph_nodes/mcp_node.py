import json
from typing import Optional
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.runnables import RunnableConfig

from schemas import AgentState, MCPSelectorOutput
from event_stream_store import global_stream_manager
from event_stream import MCPSourceEvent
from mcp_manager import MCPManager

from .utilities import load_prompt, load_json_schema, get_thread_id, get_node_logger

class MCPSelectorNode:
	def __init__(self, model: BaseChatModel, mcp_manager: MCPManager):
		self.model = model
		self.mcp_manager = mcp_manager
		self.prompt_template = load_prompt('./prompt/mcp_select.md')
		self.output_schema = load_json_schema("./prompt/mcp_selector_output.json")
		self.parser = JsonOutputParser(pydantic_object=MCPSelectorOutput)

	async def __call__(self, state: AgentState, config: RunnableConfig):
		if not self.mcp_manager:
			return {"message_latest_idx": state.get("message_latest_idx", 0)}

		logger = get_node_logger(config)
		if logger:
			logger.on_node_start("MCPSelector", state)

		thread_id = get_thread_id(config)
		current_idx = state.get("message_latest_idx", 0)
		stream = await global_stream_manager.sync_stream(thread_id, current_idx)

		user_query = state.get("user_query", "")
		
		# Get all available tools from MCP Manager
		all_tools = self.mcp_manager.get_all_tools()
		if not all_tools:
			if logger:
				# logger.on_node_end("MCPSelector", "No MCP tools available")
				pass
			return {"message_latest_idx": current_idx}

		# Filter out tools already in the event stream
		events = stream.get_all_event()
		existing_tools = set()
		for event in events:
			if isinstance(event, MCPSourceEvent):
				for tool in event.tools:
					s_name = tool.get('server_name')
					t_name = tool.get('tool_name')
					if s_name and t_name:
						existing_tools.add((s_name, t_name))
		
		filtered_tools = [
			t for t in all_tools 
			if (t['server'], t['name']) not in existing_tools
		]

		if not filtered_tools:
			# No new tools to select
			return {"message_latest_idx": current_idx}

		# Prepare prompt
		prompt = self.prompt_template
		# Replace placeholders (simplified load_prompt doesn't handle list replacement well without generic support)
		# So we do it here manually for tools list
		tools_str = json.dumps(filtered_tools, indent=2)
		# Just inject into message content if template doesn't support it directly
		# But load_prompt handles {{available_tools}}, we need {{all_mcp_tools}}
		
		event_logs = stream.get_all_event_str()
		
		input_messages = [
			SystemMessage(content=prompt.replace("{{all_mcp_tools}}", tools_str)),
			HumanMessage(content=f"Event Stream:\n{event_logs}\n\nPlease select relevant tools.")
		]
		
		try:
			response = await self.model.ainvoke(input_messages, config=config)
			model_output = ''
			internal_think = ''
			if isinstance(response.content, str):
				model_output = content
			elif isinstance(response.content, list):
				for content in response.content:
					if content['type'] == 'text':
						model_output += content['text']
					elif content['type'] == 'thinking':
						internal_think += content['thinking']
			parsed = self.parser.parse(model_output)
			
			if parsed is None:
				print("MCP Selector failed to parse")
				return {"message_latest_idx": current_idx}

			selected_list = parsed.get("selected_tools", [])
			
			if logger:
				logger.on_model_wrap("MCPSelector", model_output, parsed, usage_meta=response.usage_metadata, internal_think=internal_think)

			if not selected_list:
				return {"message_latest_idx": current_idx}

			# Enrich selected tools with full details (params, description) for the event log
			enriched_tools = []
			for selected in selected_list:
				# Find matching tool definition
				match = next((t for t in all_tools if t['server'] == selected['server_name'] and t['name'] == selected['tool_name']), None)
				if match:
					enriched_tools.append({
						"server_name": selected['server_name'],
						"tool_name": selected['tool_name'],
						"reason": selected.get('reason', ''),
						"description": match.get('description', ''),
						"parameters": match.get('parameters', {})
					})

			if enriched_tools:
				await stream.add_mcp_source_event_async(step="0", tools=enriched_tools)
				return {"message_latest_idx": current_idx + 1}
				
		except Exception as e:
			print(f"MCP Selector Error: {e}")
			raise
			
		return {"message_latest_idx": current_idx}
