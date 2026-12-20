"""Load active skill content from the DB to build agent system prompts.

Agents never embed domain knowledge in code: they declare the skill keys they
need (seed pack + role skill) and get the ACTIVE version of each, so promoting
a new skill version changes agent behaviour without a deploy. Every run records
the exact skill_version ids it used (agent_runs.input) for auditability."""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Skill, SkillVersion


@dataclass
class LoadedSkills:
    contents: dict[str, str] = field(default_factory=dict)  # key -> markdown
    version_ids: dict[str, str] = field(default_factory=dict)  # key -> skill_version_id
    missing: list[str] = field(default_factory=list)

    def as_system_prompt(self, header: str = "") -> str:
        parts = [header] if header else []
        for key, content in self.contents.items():
            parts.append(f'\n\n<skill key="{key}">\n{content}\n</skill>')
        return "".join(parts)


def load_skills(
    session: Session, keys: list[str], max_chars_per_skill: int = 12000
) -> LoadedSkills:
    out = LoadedSkills()
    for key in keys:
        row = session.execute(
            select(SkillVersion)
            .join(Skill, Skill.id == SkillVersion.skill_id)
            .where(Skill.key == key, SkillVersion.status == "active")
            .order_by(SkillVersion.version.desc())
            .limit(1)
        ).scalar_one_or_none()
        if row is None:
            out.missing.append(key)
            continue
        # The reviewer-region markers (P5 M5) are for the weekly review only; an agent
        # reads the text without them, so an empty region changes nothing it sees.
        from sova.intelligence.review_policy import strip_markers

        content = strip_markers(row.content)
        if len(content) > max_chars_per_skill:
            content = content[:max_chars_per_skill] + "\n\n[truncated for context budget]"
        out.contents[key] = content
        out.version_ids[key] = str(row.id)
    return out


# Baseline every finance agent loads (docs/design §3). Role skills are added per agent.
BASELINE_SKILLS = [
    "seed.10-analyst-standards",
    "seed.09-event-chain-reasoning",
    "seed.01-sector-taxonomy",
    "seed.04-macro-playbook",
]
