from typing import Annotated, List, Dict, Any, Union, Optional, Literal
from typing_extensions import TypedDict
import operator
from pydantic import BaseModel, Field

class PlanStep(BaseModel):
	id: str = Field(description="Step identifier such as '1' or '2.1'")
	title: str = Field(description="Concise description of the step")
	objective: str = Field(description="Stable goal for this planner step")
	done_when: List[str] = Field(default_factory=list, description="Completion criteria for the step")
	status: Literal["todo", "in_progress", "done", "failed"] = Field(description="Machine-readable status for the step")

class PlannerOutput(BaseModel):
	current_step: Union[str, int] = Field(description="The id of the active step in the steps array")
	steps: List[PlanStep] = Field(default_factory=list, description="Structured planner steps")
	progress_summary: str = Field(description="Short summary of verified progress and remaining gaps")
	replan_reason: str = Field(default="", description="Why the plan changed or why the current plan is blocked")

class ExecutorToolCallOutput(BaseModel):
	name: str = Field(description="Tool name")
	parameters: Dict[str, Any] = Field(description="Parameters for the tool")

class MCPSelectorOutput(BaseModel):
	selected_tools: List[Dict[str, str]] = Field(description="List of selected tools with server_name, tool_name, and reason")

# --- Graph State ---

class AgentState(TypedDict):
	message_latest_idx: int

	user_query: str 

	# Planner 的状态
	internal_think: str
	current_step: str
	plan_steps: List[Dict[str, Any]]
	progress_summary: str
	replan_reason: str

	# Executor 的决策
	tool_call: Optional[ExecutorToolCallOutput]
	is_step_completed: bool

	# 运行控制
	finished: bool
