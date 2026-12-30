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

One exception (P5 M5): when the version in force was chosen by the owner - activated
from Review or with `sova skills promote` (`promoted_by` set), or is not seed content at
all (a reviewer draft the owner activated) - a changed file is added as a STAGED version
and the owner's choice stays active; the report says so. `sova seed --force-skills`
activates the seed file's version anyway (and re-activates it when it already exists).
A file whose text matches an existing version never creates another one.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.execution import manifest
from sova.knowledge import universes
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
    # Seed versions staged instead of activated because the owner chose the active one.
    skill_versions_held: int = 0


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


def _stray_instrument(session: Session, symbol: str) -> Instrument | None:
    """An active row for `symbol` created without an exchange (the engine, `sova bars`
    or a strategy resolving a symbol before it was seeded): it carries the defaults
    (currency USD, no name) and must not survive beside the seeded row."""
    return session.execute(
        select(Instrument).where(
            Instrument.symbol == symbol, Instrument.exchange == "", Instrument.is_active.is_(True)
        )
    ).scalar_one_or_none()


def seed_instruments(
    session: Session, report: SeedReport, entity_by_ticker: dict[str, Entity]
) -> None:
    """Upsert the seed instruments. The seed is authoritative for exchange, currency,
    name, asset class and constraints: an existing row is updated in place (the entity
    link is kept), an exchange-less stray for the same symbol is adopted (fixed in
    place, keeping its bars) when the seeded row does not exist yet, and retired
    (`is_active=False`, noted) when it does — otherwise `sova bars`/jobs keep treating
    an NSE name as a USD instrument."""
    for spec in _load_yaml("instruments.yaml").get("instruments", []):
        symbol, exchange = spec["symbol"], spec.get("exchange", "")
        row = session.execute(
            select(Instrument).where(Instrument.symbol == symbol, Instrument.exchange == exchange)
        ).scalar_one_or_none()
        stray = _stray_instrument(session, symbol) if exchange else None
        if row is None and stray is not None:
            row = stray  # adopt: same id, so its bars and references stay attached
            row.exchange = exchange
            report.notes.append(
                f"instrument {symbol}: adopted the exchange-less row as {exchange}/"
                f"{spec.get('currency', 'USD')}"
            )
        elif row is not None and stray is not None and stray.id != row.id:
            stray.is_active = False
            report.notes.append(
                f"instrument {symbol}: retired a duplicate row without exchange "
                f"(was {stray.currency}); the {exchange} row is the one in use"
            )
        if row is None:
            row = Instrument(
                symbol=symbol,
                exchange=exchange,
                asset_class=spec["asset_class"],
                currency=spec.get("currency", "USD"),
            )
            session.add(row)
        row.exchange = exchange
        row.asset_class = spec["asset_class"]
        row.currency = spec.get("currency", "USD")
        row.name = spec.get("name")
        row.constraints = spec.get("constraints", {}) or {}
        row.is_active = True
        row.meta = {k: v for k, v in (row.meta or {}).items() if k != "manual_only"}
        ent = entity_by_ticker.get(symbol)
        if ent is not None:
            row.entity_id = ent.id
        report.instruments += 1
        session.flush()


def seed_universes(session: Session, report: SeedReport) -> None:
    """Named universes (universes.yaml) are data for code-only strategies, not rows.
    Seeding validates that every universe symbol has an instrument row: an unseeded
    name would otherwise be created by the execution engine as a USD equity and
    mis-sized (an NSE name is INR). Gaps are reported, never silently accepted."""
    named = universes.load()
    for key, spec in named.items():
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
            # A count and a few names, not 477 symbols nobody reads (S10). A screen skips
            # names without a row; `sova seed` is where to add them if wanted.
            shown = ", ".join(missing[:8]) + (", ..." if len(missing) > 8 else "")
            report.notes.append(
                f"universe {key}: {len(missing)} of {len(symbols)} symbols have no instrument "
                f"row (e.g. {shown}); they are skipped until seeded"
            )
        report.universes += 1
    if named:
        report.notes.append(f"universes validated: {report.universes}")


def seed_skill_files() -> list[tuple[str, Path]]:
    """(skill key, file) of every seed skill: domain skills (`seed.<stem>`), agent role
    skills (`agent.<stem>` from skills/agents/) and the strategies' prompts (`prompts:` in
    their strategy.yaml). README.md files are documentation."""
    skills_dir = SEED_DIR / "skills"
    if not skills_dir.exists():
        return []
    files = [
        (f"seed.{p.stem}", p) for p in sorted(skills_dir.glob("*.md")) if p.name != "README.md"
    ]
    files += [
        (f"agent.{p.stem}", p)
        for p in sorted((skills_dir / "agents").glob("*.md"))
        if p.name != "README.md"
    ]
    files += [(p.key, m.path(p.file)) for m in manifest.manifests().values() for p in m.prompts]
    return files


def _source_name(path: Path) -> str:
    """How a version names the file it came from: `agents/triage.md`, `my_fund/prompt.md`."""
    skills_dir = SEED_DIR / "skills"
    if path.is_relative_to(skills_dir):
        return str(path.relative_to(skills_dir))
    return f"{path.parent.name}/{path.name}"


def owner_chosen(version: SkillVersion | None) -> bool:
    """The owner picked this version (Review or `sova skills promote`), or it is not seed
    content (no file hash): a seed run must not take it out of force by itself."""
    if version is None:
        return False
    # `evaluation.promoted_by`: `sova skills promote` before migration 0016 recorded it there.
    return (
        bool(version.promoted_by)
        or bool((version.evaluation or {}).get("promoted_by"))
        or not (version.params or {}).get("sha256")
    )


def seed_skills(session: Session, report: SeedReport, force: bool = False) -> None:
    """Seed domain skills (`seed.<stem>`) and agent role skills (`agent.<stem>`
    from skills/agents/). README.md files are documentation, not skills. `force`
    activates the seed file's version even over an owner-chosen one (module docstring)."""
    skills_dir = SEED_DIR / "skills"
    if not skills_dir.exists():
        report.notes.append("no skills/ directory in seed pack")
        return
    for key, path in seed_skill_files():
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

        def read_versions(lock: bool = False, skill_id=skill.id):
            stmt = (
                select(SkillVersion)
                .where(SkillVersion.skill_id == skill_id)
                .order_by(SkillVersion.version.desc())
            )
            return session.execute(stmt.with_for_update() if lock else stmt).scalars().all()

        versions = read_versions()
        same = next((v for v in versions if v.params.get("sha256") == digest), None)
        if same is not None and not (force and same.status != "active"):
            report.skill_versions_unchanged += 1
            continue
        # Something will change: the same lock order as Review's activation (the skill row,
        # then its versions), so a seed run and an owner's activation never interleave.
        session.execute(select(Skill).where(Skill.id == skill.id).with_for_update())
        versions = read_versions(lock=True)
        active = next((v for v in versions if v.status == "active"), None)
        now = datetime.now(UTC)
        same = next((v for v in versions if v.params.get("sha256") == digest), None)
        if same is not None:
            if force and same.status == "rejected":
                # The owner turned this text down; a rejected version is kept for the
                # record and never loaded, forced or not.
                report.notes.append(
                    f"skill {key}: the seed file's text is v{same.version}, which was "
                    "rejected; not activated (change the file, or activate another version)"
                )
            elif force and same.status != "active":
                for v in versions:
                    if v.status == "active":
                        v.status = "retired"
                same.status, same.promoted_at, same.promoted_by = "active", now, None
                _forced(session, key, active, same)
                report.notes.append(
                    f"skill {key}: --force-skills re-activated seed v{same.version}"
                )
            report.skill_versions_unchanged += 1
            continue
        next_version = (versions[0].version + 1) if versions else 1
        held = owner_chosen(active) and not force
        evaluation: dict = {"origin": "seed pack (owner-curated)"}
        if held:
            # The owner's choice stays in force; the file's text waits beside it.
            evaluation["held_back"] = (
                f"v{active.version} was chosen by the owner and stays active; activate this "
                "version in Review, or run `sova seed --force-skills`"
            )
            report.skill_versions_held += 1
            report.notes.append(
                f"skill {key}: the seed file changed; staged as v{next_version} because the "
                f"owner-chosen v{active.version} is active (activate it in Review, or "
                "`sova seed --force-skills`)"
            )
        else:
            # Owner-curated seed content is authoritative: activate and retire the
            # previous active version. (Agent self-improvement uses staged versions.)
            for v in versions:
                if v.status == "active":
                    v.status = "retired"
        row = SkillVersion(
            skill_id=skill.id,
            version=next_version,
            content=content,
            params={"sha256": digest, "source_file": _source_name(path)},
            status="staged" if held else "active",
            parent_version_id=versions[0].id if versions else None,
            promoted_at=None if held else now,
            evaluation=evaluation,
        )
        session.add(row)
        if force and owner_chosen(active):
            session.flush()
            _forced(session, key, active, row)
        report.skill_versions_created += 1


def _forced(session: Session, key: str, before: SkillVersion | None, after: SkillVersion) -> None:
    """`--force-skills` took an owner-chosen version out of force: one `skill.activated`
    audit row, as Review's activation writes."""
    from sova.services import audit

    audit.record(
        session,
        "user",
        "skill.activated",
        actor_id="owner",
        object_type="skill_version",
        object_id=str(after.id),
        before={
            "active": str(before.id) if before else None,
            "version": before.version if before else None,
        },
        after={"active": str(after.id), "version": after.version, "skill": key},
        context={"via": "sova seed --force-skills", "rollback": False},
    )


def run_seed(session: Session, force_skills: bool = False) -> SeedReport:
    report = SeedReport()
    seed_sources(session, report)
    by_ticker = seed_entities(session, report)
    seed_instruments(session, report, by_ticker)
    seed_universes(session, report)
    seed_skills(session, report, force=force_skills)
    return report
