from typing import Optional
from langgraph.graph import StateGraph, START, END
from langgraph.types import Checkpointer
from langchain_core.language_models.chat_models import BaseChatModel

from schemas import AgentState
from interaction_handlers import UserInteractionHandler
from mcp_manager import MCPManager
from skills import SkillManager
from agent_tools.registry import ToolRegistry

from agent_compression import CompressionManager, CompressionConfig, LLMSummaryStrategy, FileOffloadStrategy, HybridStrategy
from agent_runtimes import RuntimeEnvironment

from .mcp_node import MCPSelectorNode
from .planner_node import PlannerNode
from .executor_node import ExecutorDecideNode, ExecutorExecuteNode

def should_continue(state: AgentState):
	if state.get("finished"):
		return END
	if not state.get("is_step_completed", False):
		return "executor_decide"
	return "planner"

def build_agent_graph(planner_model: BaseChatModel, executor_model: BaseChatModel, runtime: RuntimeEnvironment, checkpointer: Checkpointer, skill_manager: SkillManager, mcp_manager: Optional[MCPManager] = None, tool_registry: Optional[ToolRegistry] = None):

	# Configure Compression
	comp_config = CompressionConfig()
	strategies = [
		LLMSummaryStrategy(model=planner_model, config=comp_config),
		FileOffloadStrategy(runtime=runtime, config=comp_config, token_counter_model=planner_model),
		HybridStrategy(model=planner_model, runtime=runtime, config=comp_config)
	]
	compressor = CompressionManager(strategies=strategies, config=comp_config, model=planner_model)

	mcp_selector = MCPSelectorNode(model=planner_model, mcp_manager=mcp_manager)
	planner = PlannerNode(model=planner_model, compressor=compressor, tool_registry=tool_registry, skill_manager=skill_manager)
	executor_decide = ExecutorDecideNode(model=executor_model, compressor=compressor, tool_registry=tool_registry, skill_manager=skill_manager)

	# If tool_registry is provided, use the new ExecutorExecuteNode logic (which should be updated to use registry)
	# For now, assuming ExecutorExecuteNode has been refactored to take tool_registry
	executor_execute = ExecutorExecuteNode(tool_registry=tool_registry)

	workflow = StateGraph(AgentState)

	workflow.add_node("mcp_selector", mcp_selector)
	workflow.add_node("planner", planner)
	workflow.add_node("executor_decide", executor_decide)
	workflow.add_node("executor_execute", executor_execute)

	# Start with Planner
	workflow.add_edge(START, "planner")

	workflow.add_edge("planner", "mcp_selector")
	workflow.add_edge("mcp_selector", "executor_decide")
	workflow.add_edge("executor_decide", "executor_execute")
	workflow.add_conditional_edges(
        "executor_execute",
        should_continue,
        {
            "planner": "planner",
            "executor_decide": "executor_decide",
            END: END
        }
    )

	return workflow.compile(checkpointer=checkpointer)
