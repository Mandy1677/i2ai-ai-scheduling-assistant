"""The skill folder: short instruction files the agent loads on demand.

Each skill lives in skills/<name>/SKILL.md with a small front-matter header
(name, description). Only the names and descriptions go into the system prompt;
the agent calls the load_skill tool to read a skill's full text when it needs it.
This follows the "Agent Skills" pattern of progressive disclosure.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

SKILLS_DIR = Path(__file__).parent / "skills"


@dataclass(frozen=True)
class Skill:
    name: str
    description: str
    body: str


def _parse(path: Path) -> Skill:
    text = path.read_text(encoding="utf-8")
    meta: dict[str, str] = {}
    body = text
    if text.startswith("---"):
        _, header, body = text.split("---", 2)
        for line in header.strip().splitlines():
            key, _, value = line.partition(":")
            meta[key.strip()] = value.strip()
    return Skill(name=meta.get("name", path.parent.name), description=meta.get("description", ""), body=body.strip())


class SkillLibrary:
    def __init__(self, root: Path = SKILLS_DIR):
        self.skills = {s.name: s for s in (_parse(p) for p in sorted(root.glob("*/SKILL.md")))}

    def index(self) -> str:
        return "\n".join(f"- {s.name}: {s.description}" for s in self.skills.values())

    def load(self, name: str) -> Skill | None:
        return self.skills.get(name)
