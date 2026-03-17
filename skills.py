import os
import yaml
import glob
from typing import List, Dict, Optional

class Skill:
    def __init__(self, name: str, description: str, path: str):
        self.name = name
        self.description = description
        self.path = path

class SkillManager:
    def __init__(self, skills_dir: str = "./skills"):
        self.skills_dir = skills_dir
        self.skills: Dict[str, Skill] = {}
        self.reload_skills()

    def reload_skills(self):
        self.skills = {}
        if not os.path.exists(self.skills_dir):
            return

        # Find all SKILL.md files
        skill_files = glob.glob(os.path.join(self.skills_dir, "**", "SKILL.md"), recursive=True)
        
        for file_path in skill_files:
            try:
                with open(file_path, 'r', encoding='utf-8') as f:
                    content = f.read()
                    
                # Parse Frontmatter
                if content.startswith("---"):
                    parts = content.split("---", 2)
                    if len(parts) >= 3:
                        frontmatter_str = parts[1]
                        frontmatter = yaml.safe_load(frontmatter_str)
                        
                        name = frontmatter.get("name")
                        description = frontmatter.get("description")
                        
                        if name and description:
                            self.skills[name] = Skill(name, description, file_path)
            except Exception as e:
                print(f"Error loading skill from {file_path}: {e}")

    def get_skill_content(self, skill_name: str) -> Optional[str]:
        if skill_name in self.skills:
            try:
                with open(self.skills[skill_name].path, 'r', encoding='utf-8') as f:
                    return f.read()
            except Exception as e:
                return f"Error reading skill file: {e}"
        return None

    def get_skills_xml_prompt(self) -> str:
        if not self.skills:
            return ""
            
        xml_output = "## Available Skills\n<available_skills>\n"
        for skill in self.skills.values():
            xml_output += f"  <skill>\n"
            xml_output += f"    <name>{skill.name}</name>\n"
            xml_output += f"    <description>{skill.description}</description>\n"
            # We provide the absolute path so the agent knows where the file is
            xml_output += f"    <location>{os.path.abspath(skill.path)}</location>\n"
            xml_output += f"  </skill>\n"
        xml_output += "</available_skills>"
        return xml_output
