from typing import Optional, Dict
from .base import BaseTool, ToolResult
from skills import SkillManager

class SkillLoadTool(BaseTool):
    def __init__(self, skill_manager: SkillManager):
        self.name = "skill_load"
        self.description = "Load a specialized skill that provides domain-specific instructions and workflows."
        self.parameters_schema = {
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "The name of the skill from available_skills"
                }
            },
            "required": ["name"]
        }
        self.skill_manager = skill_manager

    async def execute(self, name: str) -> ToolResult:
        content = self.skill_manager.get_skill_content(name)
        if content:
            return ToolResult.text(f"Skill '{name}' content:\n\n{content}")
        else:
            return ToolResult.text(f"Error: Skill '{name}' not found.")
