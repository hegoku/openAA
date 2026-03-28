from typing import Optional
import asyncio
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.output_parsers import JsonOutputParser
from langchain_core.runnables import RunnableConfig
from langchain_core.exceptions import OutputParserException
from pydantic import ValidationError

from schemas import AgentState, PlannerOutput
from event_stream_store import global_stream_manager
from skills import SkillManager
from agent_tools.registry import ToolRegistry
from context_manager import ContextManager
from agent_compression import CompressionManager

from .utilities import load_prompt, load_json_schema, get_thread_id, get_node_logger, global_feedback_manager

class PlannerNode:
	def __init__(self, model: BaseChatModel, compressor: CompressionManager, tool_registry: ToolRegistry, skill_manager: Optional[SkillManager] = None):
		self.model = model
		self.compressor = compressor
		self.skill_manager = skill_manager
		self.tool_registry = tool_registry
		self.prompt_template = load_prompt('./prompt/planner.md')
		self.output_schema = load_json_schema("./prompt/code_planner_output.json")
		self.parser = JsonOutputParser(pydantic_object=PlannerOutput)
		self.context_manager = ContextManager(model)

		# Set static context once
		self.context_manager.set_system_template(self.prompt_template)
		self.context_manager.set_tools(self.tool_registry.get_tools_summary())

	async def __call__(self, state: AgentState, config: RunnableConfig):
		logger = get_node_logger(config)
		if logger:
			logger.on_node_start("Planner", state)

		thread_id = get_thread_id(config)
		current_idx = state.get("message_latest_idx", 0)
		stream = await global_stream_manager.sync_stream(thread_id, current_idx)

		# Check for external feedback
		feedbacks = await global_feedback_manager.get_and_clear(thread_id)
		if feedbacks and logger:
			logger.on_feedback_received("Planner", feedbacks)

		for fb in feedbacks:
			await stream.add_message_event_async(fb)
			current_idx += 1

		await self.compressor.compress(stream, thread_id, logger=logger)

		event_logs = stream.get_all_event_str()

		# --- Context management ---
		if self.skill_manager:
			self.skill_manager.reload_skills()
			self.context_manager.set_skills(self.skill_manager.get_skills_xml_prompt())

		self.context_manager.set_event_stream(event_logs)
		input_messages = self.context_manager.build_context()

		if logger:
			logger.on_context_usage("Planner", self.context_manager.get_usage_stats())
		# --------------------------

		retry = 0
		while True:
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
					raise OutputParserException("Failed to parse JSON from model response.")

				try:
					parsed_obj = PlannerOutput(**parsed)
				except ValidationError as e:
					raise OutputParserException(f"Missing required field: {e}")

				if logger:
					logger.on_model_wrap("Planner", model_output, parsed_obj, usage_meta=response.usage_metadata, internal_think=internal_think)

				steps = [step.model_dump() for step in parsed_obj.steps]

				await stream.add_plan_event_async(
					progress_summary=parsed_obj.progress_summary,
					current_step=str(parsed_obj.current_step),
					replan_reason=parsed_obj.replan_reason,
					steps=steps,
				)

				return {
					"message_latest_idx": current_idx + 1,
					"internal_think": internal_think,
					"current_step": str(parsed_obj.current_step),
					"plan_steps": steps,
					"progress_summary": parsed_obj.progress_summary,
					"replan_reason": parsed_obj.replan_reason,
				}
			except OutputParserException as e:
				if retry > 5: raise e
				retry += 1
				await asyncio.sleep(retry)
				input_messages.append(response)
				input_messages.append(HumanMessage("Error: Your returned JSON format is incorrect. You must strictly follow the **Output Format** for the JSON output."))
