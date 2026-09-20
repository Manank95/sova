"""Load the domain seed pack into the database (idempotent).

- knowledge/seed/*.yaml   -> sources, instruments, entities
- knowledge/seed/skills/*.md -> skills + skill_versions (v1 active) that every
  finance agent loads as baseline domain knowledge (sector taxonomy, market
  calendars, macro/commodity/forex playbooks, instrument constraints, ...).
- knowledge/seed/skills/agents/*.md -> agent role skills, keyed `agent.<stem>`

Re-running updates YAML-backed rows in place. When a seed markdown file changed,
a new version is created and ACTIVATED (the previous active version is retired):
the seed pack is owner-curated and therefore authoritative. Agent-proposed
changes take a different path (staged -> evidence -> promotion), never this one.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.models import Entity, Instrument, Skill, SkillVersion, Source

SEED_DIR = Path(__file__).parent / "seed"


@dataclass
class SeedReport:
    sources: int = 0
    instruments: int = 0
    entities: int = 0
    skills_created: int = 0
    skill_versions_created: int = 0
    skill_versions_unchanged: int = 0
    universes: int = 0
    notes: list[str] = field(default_factory=list)


def _load_yaml(name: str) -> dict:
    path = SEED_DIR / name
    if not path.exists():
        return {}
    return yaml.safe_load(path.read_text()) or {}


def seed_sources(session: Session, report: SeedReport) -> None:
    for feed in _load_yaml("sources.yaml").get("rss", []):
        row = session.execute(
            select(Source).where(Source.name == feed["name"])
        ).scalar_one_or_none()
        if row is None:
            row = Source(kind="rss", name=feed["name"], url=feed["url"], config={})
            session.add(row)
        row.url = feed["url"]
        row.is_active = bool(feed.get("active", True))
        row.config = {
            **row.config,
            "tags": feed.get("tags", []),
            "schedule": feed.get("schedule", "*/15 * * * *"),
        }
        report.sources += 1


def seed_entities(session: Session, report: SeedReport) -> dict[str, Entity]:
    by_ticker: dict[str, Entity] = {}
    for spec in _load_yaml("entities.yaml").get("entities", []):
        row = session.execute(
            select(Entity).where(Entity.kind == spec["kind"], Entity.name == spec["name"])
        ).scalar_one_or_none()
        if row is None:
            row = Entity(kind=spec["kind"], name=spec["name"])
            session.add(row)
        row.canonical = spec.get("canonical", {}) or {}
        row.tags = spec.get("tags", []) or []
        session.flush()
        if ticker := row.canonical.get("ticker"):
            by_ticker[ticker] = row
        for sym in row.canonical.get("symbols", []) or []:
            by_ticker[sym] = row
        report.entities += 1
    return by_ticker


def seed_instruments(
    session: Session, report: SeedReport, entity_by_ticker: dict[str, Entity]
) -> None:
    for spec in _load_yaml("instruments.yaml").get("instruments", []):
        row = session.execute(
            select(Instrument).where(
                Instrument.symbol == spec["symbol"], Instrument.exchange == spec.get("exchange", "")
            )
        ).scalar_one_or_none()
        if row is None:
            row = Instrument(
                symbol=spec["symbol"],
                exchange=spec.get("exchange", ""),
                asset_class=spec["asset_class"],
                currency=spec.get("currency", "USD"),
            )
            session.add(row)
        row.asset_class = spec["asset_class"]
        row.currency = spec.get("currency", "USD")
        row.name = spec.get("name")
        row.constraints = spec.get("constraints", {}) or {}
        ent = entity_by_ticker.get(spec["symbol"])
        if ent is not None:
            row.entity_id = ent.id
        report.instruments += 1


def seed_universes(session: Session, report: SeedReport) -> None:
    """Named universes (universes.yaml) are data for code-only strategies, not rows.
    Seeding validates that every universe symbol has an instrument row: an unseeded
    name would otherwise be created by the execution engine as a USD equity and
    mis-sized (an NSE name is INR). Gaps are reported, never silently accepted."""
    universes = _load_yaml("universes.yaml").get("universes", {}) or {}
    for key, spec in universes.items():
        symbols = list(dict.fromkeys(spec.get("symbols", []) or []))
        if not symbols:
            report.notes.append(f"universe {key}: no symbols")
            continue
        seeded = set(
            session.execute(
                select(Instrument.symbol).where(
                    Instrument.symbol.in_(symbols), Instrument.is_active.is_(True)
                )
            ).scalars()
        )
        missing = [s for s in symbols if s not in seeded]
        if missing:
            report.notes.append(
                f"universe {key}: {len(missing)} symbols without an instrument row: "
                + ", ".join(missing)
            )
        report.universes += 1
    if universes:
        report.notes.append(f"universes validated: {report.universes}")


def seed_skills(session: Session, report: SeedReport) -> None:
    """Seed domain skills (`seed.<stem>`) and agent role skills (`agent.<stem>`
    from skills/agents/). README.md files are documentation, not skills."""
    skills_dir = SEED_DIR / "skills"
    if not skills_dir.exists():
        report.notes.append("no skills/ directory in seed pack")
        return
    files = [
        (f"seed.{p.stem}", p) for p in sorted(skills_dir.glob("*.md")) if p.name != "README.md"
    ]
    files += [
        (f"agent.{p.stem}", p)
        for p in sorted((skills_dir / "agents").glob("*.md"))
        if p.name != "README.md"
    ]
    for key, path in files:
        content = path.read_text()
        digest = hashlib.sha256(content.encode()).hexdigest()
        title = next(
            (ln.lstrip("# ").strip() for ln in content.splitlines() if ln.startswith("#")),
            path.stem,
        )

        skill = session.execute(select(Skill).where(Skill.key == key)).scalar_one_or_none()
        if skill is None:
            skill = Skill(key=key, name=title[:200])
            session.add(skill)
            session.flush()
            report.skills_created += 1

        versions = (
            session.execute(
                select(SkillVersion)
                .where(SkillVersion.skill_id == skill.id)
                .order_by(SkillVersion.version.desc())
            )
            .scalars()
            .all()
        )
        if any(v.params.get("sha256") == digest for v in versions):
            report.skill_versions_unchanged += 1
            continue
        next_version = (versions[0].version + 1) if versions else 1
        # Owner-curated seed content is authoritative: activate and retire the
        # previous active version. (Agent self-improvement uses staged versions.)
        now = datetime.now(UTC)
        for v in versions:
            if v.status == "active":
                v.status = "retired"
        session.add(
            SkillVersion(
                skill_id=skill.id,
                version=next_version,
                content=content,
                params={"sha256": digest, "source_file": str(path.relative_to(skills_dir))},
                status="active",
                parent_version_id=versions[0].id if versions else None,
                promoted_at=now,
                evaluation={"origin": "seed pack (owner-curated)"},
            )
        )
        report.skill_versions_created += 1


def run_seed(session: Session) -> SeedReport:
    report = SeedReport()
    seed_sources(session, report)
    by_ticker = seed_entities(session, report)
    seed_instruments(session, report, by_ticker)
    seed_universes(session, report)
    seed_skills(session, report)
    return report
