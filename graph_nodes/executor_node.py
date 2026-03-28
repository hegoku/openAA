from typing import Any, Dict, List, Optional
import asyncio
import json
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableConfig
from langchain_core.exceptions import OutputParserException
from langgraph.errors import GraphInterrupt

from schemas import AgentState, ExecutorToolCallOutput
from event_stream_store import global_stream_manager
from skills import SkillManager
from agent_tools.registry import ToolRegistry
from agent_tools.base import ToolResult
from context_manager import ContextManager
from agent_compression import CompressionManager

from .utilities import load_prompt, get_thread_id, get_node_logger, global_feedback_manager

class ExecutorDecideNode:
	def __init__(self, model: BaseChatModel, compressor: CompressionManager, tool_registry: ToolRegistry, skill_manager: Optional[SkillManager] = None):
		self.compressor = compressor
		self.skill_manager = skill_manager
		self.tool_registry = tool_registry # Inject Registry
		self.prompt_template = load_prompt('./prompt/executor.md')
		self.model = model.bind_tools(self.tool_registry.get_tools_json())

		self.context_manager = ContextManager(model)
		self.context_manager.set_system_template(self.prompt_template)
		self.context_manager.set_tools(self.tool_registry.get_tools_json())

	def _build_planner_state_context(self, state: AgentState) -> str:
		current_step = str(state.get("current_step", "0"))
		plan_steps = state.get("plan_steps", [])
		active_step = next((step for step in plan_steps if str(step.get("id", "")) == current_step), None)

		return json.dumps({
			"current_step": current_step,
			"active_step": active_step,
			"progress_summary": state.get("progress_summary", ""),
			"replan_reason": state.get("replan_reason", ""),
			"steps": plan_steps,
		}, ensure_ascii=False, indent=2)

	def _extract_model_output(self, response) -> tuple[str, str]:
		model_output = ""
		internal_think = ""
		if isinstance(response.content, str):
			model_output = response.content
		elif isinstance(response.content, list):
			for content_part in response.content:
				if content_part["type"] == "text":
					model_output += content_part["text"]
				elif content_part["type"] == "thinking":
					internal_think += content_part["thinking"]
		return model_output, internal_think

	async def __call__(self, state: AgentState, config: RunnableConfig):
		logger = get_node_logger(config)
		if logger:
			logger.on_node_start("ExecutorDecide", state)

		thread_id = get_thread_id(config)
		current_idx = state.get("message_latest_idx", 0)
		stream = await global_stream_manager.sync_stream(thread_id, current_idx)

		# Check for external feedback
		feedbacks = await global_feedback_manager.get_and_clear(thread_id)
		if feedbacks:
			if logger:
				logger.on_feedback_received("Executor", feedbacks)
			for fb in feedbacks:
				await stream.add_message_event_async(fb)
				current_idx += 1
			return {
				"message_latest_idx": current_idx,
				"is_step_completed": True,
				"tool_call": None
			}

		await self.compressor.compress(stream, thread_id, logger=logger)

		# --- Context management ---
		event_logs = stream.get_all_event_str()

		# Inject available skills
		if self.skill_manager:
			self.skill_manager.reload_skills()
			self.context_manager.set_skills(self.skill_manager.get_skills_xml_prompt())

		self.context_manager.set_event_stream(event_logs)
		input_messages = self.context_manager.build_context()
		input_messages.append(HumanMessage(content=f"Current Planner State:\n{self._build_planner_state_context(state)}"))

		if logger:
			logger.on_context_usage("Executor", self.context_manager.get_usage_stats())
		# --------------------------

		retry = 0
		while True:
			try:
				response = await self.model.ainvoke(input_messages, config=config)
				model_output, internal_think = self._extract_model_output(response)
				tool_calls = getattr(response, "tool_calls", []) or []

				if logger:
					logger.on_model_wrap("Executor", model_output, {"tool_calls": tool_calls}, usage_meta=response.usage_metadata, internal_think=internal_think)

				if not tool_calls:
					return {
						"is_step_completed": True,
						"tool_call": None
					}

				if len(tool_calls) != 1:
					raise OutputParserException("Executor must call exactly one tool per turn.")

				tool_call = tool_calls[0]
				tool_name = tool_call.get("name")
				tool_args = tool_call.get("args", {})

				return {
					"is_step_completed": False,
					"tool_call": ExecutorToolCallOutput(name=tool_name, parameters=tool_args)
				}
			except OutputParserException as e:
				if retry > 5: raise e
				retry += 1
				await asyncio.sleep(retry)
				input_messages.append(response)
				input_messages.append(HumanMessage(f"Error: {e}. Use native tool calling only. Call exactly one tool when more work is needed. If the active step is complete, respond without any tool call."))

class ExecutorExecuteNode:
    def __init__(self, tool_registry: ToolRegistry):
        self.registry = tool_registry

    async def __call__(self, state: AgentState, config: RunnableConfig):
        logger = get_node_logger(config)
        if logger:
            logger.on_node_start("ExecutorExecute", state)

        thread_id = get_thread_id(config)
        current_idx = state.get("message_latest_idx", 0)
        stream = await global_stream_manager.sync_stream(thread_id, current_idx)

        tool_call = state.get("tool_call")
        current_step = state.get("current_step", "0")

        # Default state to return
        next_state = {
            "message_latest_idx": current_idx,
            "tool_call": None
        }

        if tool_call:
            name = tool_call.name
            params = tool_call.parameters

            if logger:
                logger.on_tool_start(name, params)

            await stream.add_action_event_async(step=current_step, tool_name=name, parameters=params)
            current_idx += 1

            action_id = len(stream.get_all_event()) - 1
            result_obj: ToolResult = None

            try:
                tool = self.registry.get_tool(name)
                if tool:
                    # Execute the tool
                    execution_result = await tool.execute(**params)

                    # Wrap simple string results into ToolResult for consistency
                    if isinstance(execution_result, str):
                        result_obj = ToolResult.text(execution_result)
                    elif isinstance(execution_result, ToolResult):
                        result_obj = execution_result
                    else:
                        result_obj = ToolResult.text(str(execution_result))
                else:
                    result_obj = ToolResult.text(f"Error: Tool '{name}' not found.")

            except GraphInterrupt:
                # Re-raise interrupts to pause execution (e.g. for user input)
                raise
            except Exception as e:
                print(f"!!!!Tool Exec Error: {e}")
                result_obj = ToolResult.text(f"Error: {str(e)}")

            # Process the result
            output_content = result_obj.output

            if logger:
                logger.on_tool_end(output_content)

            # Handle extra events from tool
            if result_obj.extra_events:
                # TODO: Implement a way to add generic events if stream supports it
                # For now, just log or ignore
                pass

            # Add observation unless skipped
            if not result_obj.skip_observation:
                await stream.add_observation_event_async(step=current_step, action_id=action_id, content=output_content)
                current_idx += 1

            # Update next state based on result
            next_state["message_latest_idx"] = current_idx

            # Check for stop signal (from IdleTool or others)
            if result_obj.stop_task:
                next_state["finished"] = True

        return next_state
