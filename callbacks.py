from typing import Any, Dict, List, Optional
from uuid import UUID
from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.messages.ai import UsageMetadata
from interaction_handlers import TerminalColors as Colors
from abc import ABC, abstractmethod

class BaseNodeLogger(BaseCallbackHandler, ABC):
    """
    Abstract base class for agent node loggers.
    Defines the interface for logging agent activities.
    """
    
    @abstractmethod
    def on_node_start(self, node_name: str, state: Dict[str, Any]):
        pass

    @abstractmethod
    def on_feedback_received(self, node_name: str, feedbacks: List[str]):
        pass

    @abstractmethod
    def on_compression_start(self, thread_id: str):
        pass

    @abstractmethod
    def on_compression_end(self, thread_id: str, observation_idx: int, reduced_tokens: int, method: str):
        pass

    @abstractmethod
    def on_model_request(self, node_name: str):
        pass

    @abstractmethod
    def on_model_wrap(self, node_name: str, raw_output: str, parsed_output: Any, usage_meta: UsageMetadata = None, internal_think: str = ''):
        pass

    @abstractmethod
    def on_tool_start(self, tool_name: str, tool_args: Any):
        pass

    @abstractmethod
    def on_tool_end(self, output: str):
        pass

    @abstractmethod
    def on_context_usage(self, node_name: str, usage: Dict[str, int]):
        pass

class NodeLogger(BaseNodeLogger):
    """
    Explicit logger for agent nodes (CLI version).
    Controllable via LangChain callbacks but called manually for better precision.
    """
    
    def on_node_start(self, node_name: str, state: Dict[str, Any]):
        print(f"\n{Colors.BOLD}--- Entering Node: {node_name} ---{Colors.ENDC}")
        step = state.get("current_step", "N/A")
        print(f"{Colors.BLUE}[Status] Current Step: {step}{Colors.ENDC}")

    def on_feedback_received(self, node_name: str, feedbacks: List[str]):
        print(f"{Colors.CYAN}[{node_name}] External feedback detected:{Colors.ENDC}")
        for fb in feedbacks:
            print(f"{Colors.BRIGHT_BLACK}  - {fb}{Colors.ENDC}")

    def on_compression_start(self, thread_id: str):
        print(f"{Colors.YELLOW}[Compression] Checking event stream for token reduction...{Colors.ENDC}")

    def on_compression_end(self, thread_id: str, observation_idx: int, reduced_tokens: int, method: str):
        print(f"{Colors.GREEN}[Compression] Success! Event idx:{observation_idx}, Reduced ~{reduced_tokens} tokens using {method}.{Colors.ENDC}")

    def on_model_request(self, node_name: str):
        print(f"{Colors.YELLOW}[{node_name}] Waiting for model response...{Colors.ENDC}")

    def on_model_wrap(self, node_name: str, raw_output: str, parsed_output: Any, usage_meta: UsageMetadata = None, internal_think: str = ''):
        input_token = 0
        output_token = 0
        total_token = 0
        if usage_meta:
            input_token = usage_meta.get('input_tokens', 0)
            output_token = usage_meta.get('output_tokens', 0)
            total_token = usage_meta.get('total_tokens', 0)
        print(f"\n{Colors.BLUE}>>> [{node_name}] Model Interaction (i:{input_token} tokens, o:{output_token} tokens, t:{total_token} tokens)<<<{Colors.ENDC}")
        if internal_think!='':
            print(f"{Colors.BRIGHT_BLACK}{Colors.BOLD}[Think]:{Colors.ENDC}\n{Colors.BRIGHT_BLACK}{internal_think}{Colors.ENDC}")
        print(f"{Colors.BRIGHT_BLACK}{Colors.BOLD}[Raw Output]:{Colors.ENDC}\n{Colors.BRIGHT_BLACK}{raw_output}{Colors.ENDC}")
        print(f"{Colors.BRIGHT_BLACK}{Colors.BOLD}[Parsed Structure]:{Colors.ENDC}\n{Colors.BRIGHT_BLACK}{parsed_output}{Colors.ENDC}")

    def on_tool_start(self, tool_name: str, tool_args: Any):
        print(f"\n{Colors.BLUE}>>> [Action]: {tool_name} >>>{Colors.ENDC}")
        print(f"{Colors.BRIGHT_BLACK}{tool_args}{Colors.ENDC}")

    def on_tool_end(self, output: str):
        print(f"{Colors.BLUE}<<< [Observation] <<<{Colors.ENDC}")
        display_out = str(output)[:500] + "..." if len(str(output)) > 500 else str(output)
        print(f"{Colors.BRIGHT_BLACK}{display_out}{Colors.ENDC}\n")

    def on_context_usage(self, node_name: str, usage: Dict[str, int]):
        total = usage['total'] or 1
        sys_pct = (usage['system'] / total) * 100
        skill_pct = (usage['skills'] / total) * 100
        tool_pct = (usage['tools'] / total) * 100
        evt_pct = (usage['events'] / total) * 100

        print(f"{Colors.YELLOW}[Context Usage ({node_name})] Total: {total}{Colors.ENDC}")
        print(f"{Colors.BRIGHT_BLACK}  System: {usage['system']} ({sys_pct:.1f}%) | Skills: {usage['skills']} ({skill_pct:.1f}%) | Tools: {usage['tools']} ({tool_pct:.1f}%) | Events: {usage['events']} ({evt_pct:.1f}%){Colors.ENDC}")
