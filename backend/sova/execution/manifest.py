"""Strategy folders: one folder per strategy, described by its `strategy.yaml`.

    <root>/<key>/
        strategy.yaml   this file's `Manifest`: when it runs, what it writes, what may be tuned
        __init__.py     the code: a class with `key = "<key>"` under `@register`
        spec.md         what it does and why, shown on its Spec tab
        *.md, jobs.py   its prompts and its own jobs, when it has any

Two kinds of root are read:
- `sova/strategies/`: the ones that come with Sova;
- private ones: `<repo>/private/strategies/` when it exists (its own repository, git-ignored
  here), and any folder in `SOVA_STRATEGY_DIRS`. A private folder wins over a built-in one
  of the same name.

Everything the core needs to know about a strategy is in its manifest, so the core names none:
the worker's schedule, the Operations page, the report list, the weekly review's bounds, the
note readers and the model list are all built from here. Reading a manifest never runs the
strategy's code; `sova.strategies` imports that when it is needed.

A folder that cannot be read or imported is left out and named in `faults()` (the worker's log,
`sova doctor`, the Desk): one broken strategy must not stop the others. It is NOT harmless: what
that strategy holds is not managed while it is out.

This runs code from the folders it is given. One with a file that anyone on the machine can
write to is refused before any of it is imported.
"""

from __future__ import annotations

import logging
import os
import re
import stat
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from sova.config import REPO_ROOT, env_value, get_settings

log = logging.getLogger("sova.execution.manifest")

FILE = "strategy.yaml"
BUILT_IN = Path(__file__).resolve().parents[1] / "strategies"
PRIVATE = REPO_ROOT / "private" / "strategies"
KEY = re.compile(r"[a-z][a-z0-9_]{1,59}")
JOB = re.compile(r"[a-z][a-z0-9_.]{1,59}")
CORE_PROMPTS = Path(__file__).resolve().parents[1] / "knowledge" / "seed" / "skills" / "agents"
# The yardsticks of every backtest: never funded, never traded (execution/yardsticks.py).
YARDSTICKS = ("null_buy_hold", "null_random")
RESERVED = (*YARDSTICKS, "all", "chat")  # the last two name readers of the owner's notes
TICK = "tick"  # `run: tick`: one ordinary run of the strategy, no code of its own needed


class _Part(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Job(_Part):
    """One scheduled job of the strategy."""

    job: str  # its key, e.g. "my_fund.scan"; unique in the whole worker
    # UTC crontab, weekdays 0/7 = Sunday. `SOVA_CRON_<JOB>` in .env overrides it.
    cron: str
    # "tick": one more ordinary run, besides the evening's; or "<module>:<function>" inside the
    # folder, e.g. "jobs:job_screen".
    run: str = TICK
    title: str = ""  # what it does, in a few words, for the Operations page
    # Agent keys its runs are recorded under, when they are not the job's own key.
    recorded_as: list[str] = Field(default_factory=list)

    @field_validator("job")
    @classmethod
    def _job(cls, value: str) -> str:
        if not JOB.fullmatch(value):
            raise ValueError("a job key is lower-case letters, digits, dots and underscores")
        return value

    @field_validator("cron")
    @classmethod
    def _cron(cls, value: str) -> str:
        if len(value.split()) != 5:
            raise ValueError("a cron line has five fields")
        return value

    @field_validator("run")
    @classmethod
    def _run(cls, value: str) -> str:
        if value != TICK and not re.fullmatch(r"[a-z_][a-z0-9_]*:[a-z_][a-z0-9_]*", value):
            raise ValueError('`run` is "tick" or "<module>:<function>"')
        return value

    @property
    def when(self) -> str:
        """The crontab in force: the owner's `SOVA_CRON_<JOB>` when set, else the file's."""
        return env_value("SOVA_CRON_" + self.job.upper().replace(".", "_")) or self.cron


class Prompt(_Part):
    """A prompt file of the folder, seeded as a versioned skill."""

    key: str  # "agent.my_fund"
    file: str
    # The agent whose scored calls record this prompt's version: the weekly review may then
    # draft changes to it. Without one, `why_not` says why it may not.
    reviewed_as: str | None = None
    why_not: str = ""

    @model_validator(mode="after")
    def _one(self) -> Prompt:
        if (self.reviewed_as is None) != bool(self.why_not):
            raise ValueError("give either `reviewed_as` or `why_not`")
        return self


class AgentFact(_Part):
    """A model-calling agent of the strategy, for `sova agents` and the cost view."""

    name: str
    kind: Literal["strategy", "research"] = "strategy"
    a_call_of_it: str = ""  # how one of its calls is named in a sentence: "a daily pick"


class Reader(_Part):
    """The strategy's agent reads the owner's notes: how that reader is named on screen."""

    label: str
    about: str


class Report(_Part):
    """A directory of Markdown reports the strategy writes under `data/reports/`."""

    directory: str
    pattern: str  # of the file name without .md; named groups date, tag, market, variant
    kind: str  # may contain "{tag}"
    tags: list[str] = Field(default_factory=list)  # every value {tag} takes
    changes_heading: str = ""  # the section that says what changed since the last one
    changes_in: list[str] = Field(default_factory=list)  # the tags whose reports have it
    moved_by: str = ""  # the SOVA_* variable that names another directory for them

    @property
    def kinds(self) -> list[str]:
        """Every kind these reports can be listed under."""
        return [self.kind.replace("{tag}", tag) for tag in self.tags] or [self.kind]

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, value: str) -> str:
        if "date" not in re.compile(value).groupindex:
            raise ValueError("the pattern needs a named group `date`")
        return value


class Bound(_Part):
    """How far the weekly review may propose to move one setting."""

    kind: Literal["int", "float"]
    lo: int | float
    hi: int | float
    source: str  # where the range comes from


class Tuning(_Part):
    params: dict[str, Bound]
    backtest: bool = True
    no_backtest: str = ""  # why it cannot be measured by a backtest
    below: list[tuple[str, str]] = Field(default_factory=list)  # (a, b): a stays under b
    operator: str | None = None  # the agent whose calls it acts on


class Yardstick(_Part):
    """A rule without a model that answers the same question as the strategy's agent."""

    agent: str
    label: str


class Evidence(_Part):
    """When there is enough to judge the strategy's agent by."""

    ledger: str
    needed: int
    unit: Literal["scored calls", "scored sessions"]
    since: datetime | None = None


class Command(_Part):
    """A `sova <name>` command of the strategy. `run` names the function that is given the
    command's empty argument parser; it is only imported when the command is used."""

    help: str
    run: str  # "<module>:<function>"


class Manifest(_Part):
    key: str
    spec: str = "spec.md"  # may be a sibling's: "../momentum_us/spec.md"
    schedule: list[Job] = Field(default_factory=list)
    # Jobs of the core that also run it (its next run counts them): the intraday engine's.
    runs_in: list[str] = Field(default_factory=list)
    prompts: list[Prompt] = Field(default_factory=list)
    agents: dict[str, AgentFact] = Field(default_factory=dict)
    notes: Reader | None = None
    reports: list[Report] = Field(default_factory=list)
    universes: str = ""  # its own symbol lists, in the format of knowledge/seed/universes.yaml
    # "<module>:<list>": how its stored reasons read in plain words, as (pattern, function of the
    # match) pairs (api/v1/wording.py).
    wording: str = ""
    # Event types it stores as the data pack behind its own calls: they are not news.
    own_events: list[str] = Field(default_factory=list)
    # Exactly one: what the weekly review may tune, or why it may tune nothing.
    tuning: Tuning | None = None
    not_tunable: str = ""
    yardsticks: list[Yardstick] = Field(default_factory=list)
    evidence: Evidence | None = None
    commands: dict[str, Command] = Field(default_factory=dict)
    folder: Path = Field(exclude=True)
    private: bool = Field(default=False, exclude=True)

    @model_validator(mode="after")
    def _whole(self) -> Manifest:
        if not KEY.fullmatch(self.key) or self.key != self.folder.name:
            raise ValueError(f"`key` must be the folder's name ({self.folder.name})")
        if (self.tuning is None) != bool(self.not_tunable):
            raise ValueError("give either `tuning` or `not_tunable`")
        for name in [self.spec, *(p.file for p in self.prompts), self.universes or self.spec]:
            self.path(name)
        return self

    def path(self, name: str) -> Path:
        """A file of this folder, or of a sibling folder under the same root."""
        found = (self.folder / name).resolve()
        if not found.is_relative_to(self.folder.parent.resolve()):
            raise ValueError(f"{name} is outside the strategies folder")
        return found

    @property
    def shown_as(self) -> str:
        """The folder as the screen names it, without the machine's own path."""
        try:
            return str(self.folder.relative_to(REPO_ROOT))
        except ValueError:
            return f"{self.folder.parent.name}/{self.folder.name}"


# --------------------------------------------------------------------------- reading
@dataclass(frozen=True)
class Fault:
    """Something wrong with a strategy. `out`: it does not run at all, so what it holds is not
    being managed; otherwise one part of it does not work and the rest does."""

    out: bool
    why: str


_FAULTS: dict[str, Fault] = {}


def fault(where: str, why: object, out: bool = True) -> None:
    """Record what is wrong with a strategy, loudly, once. Reasons add up; one that leaves the
    strategy out decides."""
    text, before = str(why)[:500], _FAULTS.get(where)
    if before is not None and text in before.why:
        return
    log.error("strategy %s %s: %s", where, "is left out" if out else "has a fault", text)
    _FAULTS[where] = Fault(
        out or (before is not None and before.out),
        text if before is None else f"{before.why}; {text}"[:1000],
    )


def faults() -> dict[str, Fault]:
    """Everything found wrong so far, by strategy (or by the root folder that was refused)."""
    manifests()
    return dict(_FAULTS)


def _refusal(path: Path, private: bool = True) -> str | None:
    """Why nothing in this folder may be used, or None. Its files count too: whoever can write
    one of them decides what Sova runs."""
    try:
        if not path.is_dir():
            return "it is not a folder"
        for item in [path, *(p for p in path.rglob("*") if "__pycache__" not in p.parts)]:
            info = item.stat()
            if info.st_mode & stat.S_IWOTH:
                return f"anyone on this machine can write to {item.name}, and it would be run"
            if private and info.st_uid not in (os.getuid(), 0):
                return f"{item.name} belongs to another user of this machine, and it would be run"
    except OSError as exc:
        return f"it cannot be read ({type(exc).__name__})"
    return None


def _root_refusal(root: Path) -> str | None:
    try:
        mode = root.stat().st_mode
    except OSError as exc:
        return f"it cannot be read ({type(exc).__name__})"
    if not stat.S_ISDIR(mode):
        return "it is not a folder"
    return "anyone on this machine can write to it" if mode & stat.S_IWOTH else None


def private_roots() -> list[Path]:
    """The private roots in force, those of `SOVA_STRATEGY_DIRS` first."""
    listed = [Path(p).expanduser() for p in get_settings().strategy_dirs.split(os.pathsep) if p]
    roots = []
    for root in [*listed, *([PRIVATE] if PRIVATE.is_dir() else [])]:
        # Named by its last two parts: the machine's own path is for the log only.
        name = "/".join(root.parts[-2:])
        why = "SOVA_STRATEGY_DIRS takes absolute paths" if not root.is_absolute() else None
        if why := why or _root_refusal(root):
            log.error("strategies folder %s is not used: %s", root, why)
            fault(name, f"no strategy in this folder is read: {why}")
        elif root.resolve() not in [r.resolve() for r in roots]:
            roots.append(root)
    return roots


def load(folder: Path, private: bool = False) -> Manifest:
    """One folder's manifest. Raises ValueError when it is not right."""
    if why := _refusal(folder, private):
        raise ValueError(why)
    try:
        data = yaml.safe_load((folder / FILE).read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise ValueError(f"{FILE} is not valid YAML: {exc}") from exc
    if not isinstance(data, dict):
        raise ValueError(f"{FILE} is empty")
    manifest = Manifest(**{**data, "folder": folder, "private": private})
    for name in ["__init__.py", *(p.file for p in manifest.prompts)]:
        if not manifest.path(name).is_file():
            raise ValueError(f"{name} is missing")
    return manifest


def _claims(m: Manifest) -> list[tuple[str, str]]:
    """What a strategy may not share with another: a copied folder keeps the first one's names,
    and would otherwise take over its jobs, its prompt or its reports."""
    return [
        *(("job", j.job) for j in m.schedule),
        *(("prompt", p.key) for p in m.prompts),
        *(("agent", key) for key in m.agents),
        *(("report folder", r.directory) for r in m.reports),
        *(("command", name) for name in m.commands),
    ]


@lru_cache(maxsize=1)
def manifests() -> dict[str, Manifest]:
    """Every strategy folder by key, in alphabetical order. Read once a process.

    A private folder that cannot be used blocks its name: the built-in strategy of that name
    does not quietly run in its place. Where two claim one name, the built-in one keeps it."""
    seen = {k.strip() for k in get_settings().strategies_off.split(",") if k.strip()}
    read: list[Manifest] = []
    for root, private in [*((r, True) for r in private_roots()), (BUILT_IN, False)]:
        for folder in sorted(p.parent for p in root.glob(f"*/{FILE}")):
            if folder.name in seen:
                continue  # switched off, or a private folder of the same name came first
            seen.add(folder.name)
            try:
                if folder.name in RESERVED:
                    raise ValueError("this name belongs to Sova itself")
                read.append(load(folder, private))
            except Exception as exc:  # noqa: BLE001 - a bad folder must not stop the others
                fault(folder.name, exc)
    found: dict[str, Manifest] = {}
    taken = {("prompt", f"agent.{p.stem}"): "the core" for p in CORE_PROMPTS.glob("*.md")}
    for manifest in sorted(read, key=lambda m: m.private):
        claims = _claims(manifest)
        clash = next((claim for claim in claims if claim in taken), None)
        if clash is not None:
            fault(manifest.key, f"the {clash[0]} {clash[1]} is already {taken[clash]}'s")
            continue
        taken.update(dict.fromkeys(claims, manifest.key))
        found[manifest.key] = manifest
    return dict(sorted(found.items()))


def extension(manifest: Manifest, target: str) -> Any:
    """`<module>:<function>` of the folder. Imports the strategy's code."""
    import importlib

    module, function = target.split(":")
    return getattr(importlib.import_module(f"sova.strategies.{manifest.key}.{module}"), function)


def runner(manifest: Manifest, job: Job) -> Callable[[], None]:
    """The function a scheduled job calls."""
    if job.run != TICK:
        return extension(manifest, job.run)
    from sova.worker.strategy_jobs import job_strategy_tick

    return lambda: job_strategy_tick(manifest.key)


def recorded_as(manifest: Manifest, job: Job) -> tuple[str, ...]:
    """The agent keys a job's runs are found under."""
    if job.recorded_as:
        return tuple(job.recorded_as)
    return (f"strategy.{manifest.key}",) if job.run == TICK else (job.job,)
