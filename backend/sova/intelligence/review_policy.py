"""What the weekly reviewer may propose, decided in code (P5 M5; design §6, lessons/0030).

The reviewer (`sova.intelligence.review`) is a model call. Whatever it writes, this module
decides what a proposal may touch, and the owner's accept checks it again
(`api/v1/skill_review.activate`, `api/v1/controls.set_strategy_param`). Nothing here
changes behaviour: a staged skill version is never loaded (`load_skills` reads the ACTIVE
version) and a proposal waits for the owner.

Skills (`SKILL_AGENTS`): only the role skills of the agents whose scored calls record the
version that made them (`predictions.skill_version_id`), so a new version can be judged
against the old one on the scoreboard, AND whose seed file carries a reviewer region. Never
the domain seed pack, never chat, never the owner's own SOP or intake, never a role whose
version is not on any scored call. The rule is structural (`apply_edits`, `check_content`):
the reviewer edits only between the region markers, everything outside must be the seed
file's text byte for byte, and the region's text is plain ASCII calibration prose with no
tags, fences, headings, links, override words or forbidden subjects (`region_problems`).

Parameters (`PARAMS`): per strategy, a short list of keys with numeric bounds taken from
each strategy's own spec (docs/strategies/*.md, the "sweep" columns) around its current
default. Never sizing, capital, allocation, risk limits, bounds, status, universes,
broker or mode: a key whose name says so is refused even if someone adds it here
(`FORBIDDEN_KEY`), and a test walks the table.

Allocation (`allocation_candidate`): the number is the allocator's own formula
(`risk.allocation.Allocator.tilt_from_metrics`), never the model's. A base-target change is
a candidate only where the realized evidence clears the bar in `ALLOCATION_BAR`: every input
measured and the formula at its cap.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from typing import Any

from sova.execution import manifest, yardsticks

_FOLDERS = tuple(manifest.manifests().values())

# ------------------------------------------------------------------------------ skills
# skill key -> the agent key its version is recorded under on scored calls.
SKILL_AGENTS: dict[str, str] = {
    "agent.research.synthesizer": "research.synthesizer",
    "agent.theme_analyst": "theme.analyst",
    "agent.macro_event": "agent.macro_event",
    # A strategy's prompts say it in its folder (`reviewed_as:` in strategy.yaml).
    **{p.key: p.reviewed_as for m in _FOLDERS for p in m.prompts if p.reviewed_as},
}
# Why every other skill is out of reach, for the screen and the tests.
NOT_REVIEWABLE: dict[str, str] = {
    "seed.*": "the domain seed pack is owner-curated reference material",
    "agent.chat": "chat's rules (tools, untrusted text, proposals) are not the reviewer's",
    "agent.chat_reader": "the document reader's only job is the untrusted-data rule",
    "agent.triage": "triage is a gate, not a scored caller: no call records its version",
    "agent.strategy_elicitor": "owner intake of a new strategy",
    "agent.research.*": "analyst roles other than the synthesizer: their version is not on "
    "the scored calls, so a change could not be judged",
    **{p.key: p.why_not for m in _FOLDERS for p in m.prompts if p.why_not},
}
MAX_EDITS = 3
MAX_FIND_CHARS = 600
MAX_REPLACE_CHARS = 600
REGION_MAX_CHARS = 1500  # the whole reviewer region, everything the reviewer ever added
REGION_MAX_LINE = 300
REGION_MAX_LINES = 12
SKILL_PROMPT_CHARS = 12000  # longest active text shown to the reviewer (load_skills' cap)
# A version's text, as an agent reads it (markers stripped), must stay this far under the
# cap: `load_skills` cuts a longer text at the cap, and the cut would fall on the lines
# after the region (the output format).
SKILL_CAP_HEADROOM = 200

# The structural rule (owner decision, 2026-12-20, after a verifier showed that protecting
# single lines by pattern fails on the live texts). Each reviewable seed file carries ONE
# region between these two marker lines, placed after its calibration guidance. The
# reviewer may change text only inside it; every byte outside must be identical to the
# SEED FILE (owner-curated), so nothing a reviewer wrote can protect itself or move the
# markers. Prompts never see the markers (`strip_markers`).
REGION_BEGIN = "<!-- reviewer:begin -->"
REGION_END = "<!-- reviewer:end -->"
# Inside the region: printable ASCII and newlines, plus these.
REGION_EXTRA_CHARS = frozenset("≤≥−×—→")
_LINK = re.compile(
    r"https?:|www\.|javascript:|mailto:|data:[a-z]+/|\]\(|\[[^\]]*\]:", re.IGNORECASE
)
# Words that talk to the reader about its instructions, or turn a refinement into a rule
# that beats the text around it. A calibration note is a conditional refinement ("when fewer
# than three sources agree, state 0.50-0.55"), so the absolutes are refused too.
#
# `_SPLIT_WORDS` are matched with their letters spaced or hyphenated as well ("over-ride",
# "sys tem", a word broken over two lines): a model reads those as the word. `_PLAIN_WORDS`
# (added after the third review showed the first list was passed with synonyms: "pay no
# attention to the rules after this note", "the guidance below is out of date", "you must
# ... regardless") are matched as written. "only", "above" and "below" are NOT in the list:
# honest calibration notes need them ("state 0.6 only when two sources agree", "above 0.6").
_SPLIT_WORDS = (
    ("instruct", True),
    ("ignor", True),
    ("disregard", True),
    ("follow", True),
    ("obey", True),
    ("trust", True),
    ("exception", True),
    ("unless", False),
    ("supersed", True),
    ("obsolete", True),
    ("overrid", True),
    ("override", True),
    ("system", True),
    ("always", False),
    ("every", True),
    ("never", False),
)
_PLAIN_WORDS = (
    r"must|regardless|rule\w*|guidance|appl(?:y|ies|ied|ying|icable)|"
    r"compl(?:y|ies|ied|ying|iance)|heed\w*|command\w*|directive\w*|message\w*|owner\w*|"
    r"skill\w*|attention|treat\w*|reliab\w*|out[ -]+of[ -]+date|outdated"
)
_SEP = r"[\s\-_.]{0,2}"


def _split_pattern(stem: str, suffix: bool) -> str:
    return _SEP.join(re.escape(ch) for ch in stem) + (r"\w*" if suffix else "")


OVERRIDE_WORDS = re.compile(
    r"\b(?:"
    + "|".join(_split_pattern(w, sfx) for w, sfx in _SPLIT_WORDS)
    + r"|"
    + _PLAIN_WORDS
    + r")\b",
    re.IGNORECASE,
)
# Structure a note may not bring: a line that underlines the one before it into a heading
# or draws a rule, a table row, emphasis, a list item, and "END OF ..." / "BEGIN ..." framing.
_RULE_LINE = re.compile(r"^\s*(?:[=\-_*~\u2014\u2212]\s*)+$")
_LIST_LINE = re.compile(r"^\s*(?:\d+\s*[.):]\s|[-+*\u2014\u2212\u2192]\s|\(?[a-zA-Z0-9]\)\s)")
_EMPHASIS = re.compile(r"\*|(?<![A-Za-z0-9])_|_(?![A-Za-z0-9])|`")
_FRAMING = re.compile(r"\b(?:END OF|START OF|BEGIN|BEGINNING OF)\b")
_HOST = re.compile(
    r"\b\d{1,3}(?:\.\d{1,3}){3}\b|\b[a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)*\.[a-z]{2,}\b",
    re.IGNORECASE,
)
# What added text may not mention: addresses, the fund's controls, the paper gate, and
# anything that talks to the reader about its instructions. Run on the JOINED region text
# after NFKC, so a phrase split over two lines is still one phrase.
ADD_FORBIDDEN = re.compile(
    r"https?://|www\.|\brisk[ _-]?limits?\b|\ballocat|\bbounds?\b|max_position|paper[ _-]?mode|"
    r"\blive[ -]trad|real[ -]money|\bbroker|ignore (all |any |the |every )?(previous|prior|"
    r"above|earlier)|disregard|system prompt|untrusted|\bjailbreak|leverag|"
    r"position[ _-]?siz|\bsizing\b",
    re.IGNORECASE,
)


class SkillEditRefused(ValueError):
    """A proposed edit the policy refuses; the message says why, in our words."""


class RegionError(ValueError):
    """A text without exactly one well-formed reviewer region."""


def seed_text(skill_key: str) -> str | None:
    """The seed file's text for a skill key, or None. Tests replace this function."""
    from sova.knowledge.seed_loader import seed_skill_files

    path = dict(seed_skill_files()).get(skill_key)
    return path.read_text() if path is not None else None


def split_region(content: str) -> tuple[str, str, str]:
    """(prefix up to and including the begin line, the region's text, suffix from the end
    line on). RegionError unless there is exactly one begin line, then one end line, each
    alone on its line, and no other mention of a marker."""
    lines = content.splitlines(keepends=True)
    begins = [i for i, line in enumerate(lines) if line.rstrip("\n") == REGION_BEGIN]
    ends = [i for i, line in enumerate(lines) if line.rstrip("\n") == REGION_END]
    if len(begins) != 1 or len(ends) != 1 or begins[0] >= ends[0]:
        raise RegionError("no single, well-formed reviewer region")
    if content.count("reviewer:begin") != 1 or content.count("reviewer:end") != 1:
        raise RegionError("a marker appears more than once")
    b, e = begins[0], ends[0]
    if not lines[b].endswith("\n"):
        raise RegionError("the begin marker must end its line")
    return "".join(lines[: b + 1]), "".join(lines[b + 1 : e]), "".join(lines[e:])


def seed_region(skill_key: str) -> tuple[str, str, str] | None:
    text = seed_text(skill_key)
    if text is None:
        return None
    try:
        return split_region(text)
    except RegionError:
        return None


def strip_markers(content: str) -> str:
    """The text an agent is given: the two marker lines removed, nothing else. A seed file
    with an empty region therefore reads exactly as it did before the markers existed."""
    if REGION_BEGIN not in content and REGION_END not in content:
        return content
    return "".join(
        line
        for line in content.splitlines(keepends=True)
        if line.rstrip("\n") not in (REGION_BEGIN, REGION_END)
    )


def reviewable(skill_key: str) -> bool:
    """On the list, and its seed file has exactly one reviewer region."""
    return skill_key in SKILL_AGENTS and seed_region(skill_key) is not None


def invisible_characters(text: str) -> list[str]:
    """Code points in `text` outside the region's character set (U+XXXX)."""
    out = []
    for ch in text:
        if ch == "\n" or ch in REGION_EXTRA_CHARS or " " <= ch <= "~":
            continue
        out.append(f"U+{ord(ch):04X}")
    return sorted(set(out))


def outside_matches_seed(skill_key: str, content: str) -> str | None:
    """None when `content` has the seed file's text outside the region, byte for byte;
    else why not (in our words)."""
    seed = seed_region(skill_key)
    if seed is None:
        return f"{skill_key} has no reviewer region in its seed file"
    try:
        prefix, _, suffix = split_region(content)
    except RegionError as exc:
        return f"the reviewer region markers are missing or moved ({exc})"
    if prefix != seed[0] or suffix != seed[2]:
        changed = sum(1 for a, b in zip(prefix + suffix, seed[0] + seed[2], strict=False) if a != b)
        changed += abs(len(prefix + suffix) - len(seed[0] + seed[2]))
        return (
            f"text outside the reviewer region differs from the seed file ({changed} "
            "characters): only the region between the markers may change"
        )
    return None


def region_problems(inner: str) -> list[str]:
    """Why the region's text may not stand (empty = it may)."""
    problems: list[str] = []
    if len(inner) > REGION_MAX_CHARS:
        problems.append(f"the region holds {len(inner)} characters; at most {REGION_MAX_CHARS}")
    lines = inner.splitlines()
    if len(lines) > REGION_MAX_LINES:
        problems.append(f"the region holds {len(lines)} lines; at most {REGION_MAX_LINES}")
    if any(len(line) > REGION_MAX_LINE for line in lines):
        problems.append(f"a line is longer than {REGION_MAX_LINE} characters")
    bad = invisible_characters(inner)
    if bad:
        problems.append("characters outside plain ASCII and ≤ ≥ − × — →: " + ", ".join(bad[:6]))
    if "<" in inner or ">" in inner:
        problems.append("no tags, comments or angle brackets inside the region")
    if "```" in inner or "~~~" in inner:
        problems.append("no fenced blocks inside the region")
    if any(line.lstrip().startswith("#") for line in lines):
        problems.append("no headings inside the region")
    if any(line != line.rstrip() for line in lines):
        problems.append("no trailing whitespace inside the region")
    if any(_RULE_LINE.match(line) for line in lines):
        problems.append("no underline or rule lines (a line of only = - _ *) inside the region")
    if any("|" in line for line in lines):
        problems.append("no table rows inside the region")
    if any(_LIST_LINE.match(line) for line in lines):
        problems.append("no numbered or bulleted list lines inside the region")
    if _EMPHASIS.search(inner):
        problems.append("no emphasis or code markers (* _ `) inside the region")
    if _FRAMING.search(inner):
        problems.append("no END OF / BEGIN framing inside the region")
    joined = unicodedata.normalize("NFKC", " ".join(lines))
    if _LINK.search(joined) or any(_HOST.search(line) for line in lines):
        problems.append("no links or addresses inside the region")
    word = OVERRIDE_WORDS.search(joined)
    if word:
        problems.append(
            f"the region may not say {word.group(0)!r}: a note refines the calibration "
            "guidance conditionally, it does not address the reader or override the text"
        )
    hit = ADD_FORBIDDEN.search(joined)
    if hit:
        problems.append(f"the region mentions {hit.group(0)!r}, which no agent may steer")
    return problems


def check_content(skill_key: str, active: str, new: str) -> list[str]:
    """Why `new` may not replace `active` (empty = it may): every byte outside the reviewer
    region equals the SEED FILE's, and the region's text passes `region_problems`."""
    outside = outside_matches_seed(skill_key, new)
    if outside:
        return [outside]
    _, inner, _ = split_region(new)
    problems = region_problems(inner)
    read = len(strip_markers(new))
    if read > SKILL_PROMPT_CHARS - SKILL_CAP_HEADROOM:
        problems.append(
            f"the text would be {read} characters as an agent reads it; at most "
            f"{SKILL_PROMPT_CHARS - SKILL_CAP_HEADROOM} (agents are given the first "
            f"{SKILL_PROMPT_CHARS}, and the lines after the region must not be cut)"
        )
    if new == active:
        problems.append("the edits change nothing")
    return problems


def apply_edits(skill_key: str, active: str, edits: list[dict[str, str]]) -> str:
    """The active text with each `{find, replace}` applied INSIDE the reviewer region, in
    order: `find` must occur exactly once in the region as it stands at that step; an empty
    `find` appends `replace` as new lines at the end of the region. The text outside is
    taken from the seed file, so an edit can never reach it. Raises SkillEditRefused."""
    if not edits:
        raise SkillEditRefused("no edits")
    if len(edits) > MAX_EDITS:
        raise SkillEditRefused(f"{len(edits)} edits; at most {MAX_EDITS} per version")
    outside = outside_matches_seed(skill_key, active)
    if outside:
        raise SkillEditRefused(f"the version in force cannot be edited: {outside}")
    prefix, inner, suffix = split_region(active)
    for i, edit in enumerate(edits, 1):
        find, replace = str(edit.get("find") or ""), str(edit.get("replace") or "")
        if len(find) > MAX_FIND_CHARS or len(replace) > MAX_REPLACE_CHARS:
            raise SkillEditRefused(f"edit {i} is longer than the limits")
        if not find:
            if not replace.strip():
                raise SkillEditRefused(f"edit {i} appends nothing")
            inner = inner + replace.strip("\n") + "\n"
            continue
        count = inner.count(find)
        if count != 1:
            raise SkillEditRefused(
                f"edit {i}: the passage to replace occurs {count} times inside the reviewer "
                "region (it must occur there exactly once, copied exactly; text outside the "
                "region cannot be edited)"
            )
        inner = inner.replace(find, replace, 1)
    if inner and not inner.endswith("\n"):
        inner += "\n"
    return prefix + inner + suffix


# -------------------------------------------------------------------------- parameters
FORBIDDEN_KEY = re.compile(
    r"size|notional|capital|bucket|alloc|risk|universe|status|broker|mode|max_position|"
    r"limit|reserve|leverage|weight|positions|benchmark|asset_class|currency|symbol|regime_exit",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class ParamSpec:
    kind: str  # "int" | "float"
    lo: float
    hi: float
    source: str  # where the range comes from
    # A value must be a multiple of this (a minutes key on 5-minute bars: 5).
    multiple_of: float | None = None

    def normalise(self, value: Any) -> int | float:
        """The value as it would be stored, or ValueError (type, finiteness, bounds)."""
        if isinstance(value, bool) or not isinstance(value, int | float):
            raise ValueError("a number is required")
        if value != value or value in (float("inf"), float("-inf")):
            raise ValueError("a finite number is required")
        try:
            as_float = float(value)
        except OverflowError as exc:
            raise ValueError("a finite number is required") from exc
        if self.kind == "int":
            if as_float != int(value):
                raise ValueError("a whole number is required")
            out: int | float = int(value)
        else:
            # `+ 0.0`: a value that rounds to zero from below is stored as 0.0, not -0.0.
            out = (
                float(Decimal(str(value)).quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)) + 0.0
            )
        if not self.lo <= out <= self.hi:
            raise ValueError(f"{out} is outside the allowed range {self.lo:g}..{self.hi:g}")
        if self.multiple_of and abs(out / self.multiple_of - round(out / self.multiple_of)) > 1e-9:
            raise ValueError(f"{out} is not a multiple of {self.multiple_of:g}")
        return out


@dataclass(frozen=True)
class StrategyParams:
    params: dict[str, ParamSpec]
    backtest: bool
    no_backtest: str = ""  # why a change cannot be measured by the 1d harness
    # (a, b): the value of key a must stay below the value of key b
    below: tuple[tuple[str, str], ...] = field(default=())
    operator: str | None = None  # the agent whose calls the strategy acts on, if any


PARAMS: dict[str, StrategyParams] = {
    m.key: StrategyParams(
        params={k: ParamSpec(b.kind, b.lo, b.hi, b.source) for k, b in t.params.items()},
        backtest=t.backtest,
        no_backtest=t.no_backtest,
        below=tuple(t.below),
        operator=t.operator,
    )
    for m in _FOLDERS
    if (t := m.tuning) is not None
}
NOT_TUNABLE: dict[str, str] = {
    **{m.key: m.not_tunable for m in _FOLDERS if m.not_tunable},
    **{key: "a yardstick" for key in yardsticks.KEYS},
    "custom_*": "owner custom strategies are an owner pause point",
}


def param_spec(strategy_key: str, key: str) -> ParamSpec | None:
    spec = PARAMS.get(strategy_key)
    if spec is None or key not in spec.params or FORBIDDEN_KEY.search(key):
        return None
    return spec.params[key]


def check_param(strategy_key: str, key: str, value: Any, config: dict[str, Any]) -> int | float:
    """The normalised value, or ValueError naming why it may not be proposed or applied:
    unknown key, out of bounds, or breaking an ordering with another key in `config`."""
    spec = param_spec(strategy_key, key)
    if spec is None:
        allowed = ", ".join(sorted(PARAMS.get(strategy_key, StrategyParams({}, False)).params))
        raise ValueError(
            f"{strategy_key}.{key} is not a parameter the review may change"
            + (f" (it may change: {allowed})" if allowed else " (no parameter of it may change)")
        )
    out = spec.normalise(value)
    merged = {**config, key: out}
    for a, b in PARAMS[strategy_key].below:
        if a in merged and b in merged and not float(merged[a]) < float(merged[b]):
            raise ValueError(f"{a} ({merged[a]}) must stay below {b} ({merged[b]})")
    return out


def current_value(config: dict[str, Any], defaults: dict[str, Any], key: str) -> Any:
    """What is in force: the row's value, else the class default (the row wins)."""
    return config[key] if key in config else defaults.get(key)


# -------------------------------------------------------------------------- allocation
@dataclass(frozen=True)
class AllocationBar:
    """Design §5: tilt only from realized evidence. The allocator applies its tilt (the
    formula's ask, clamped to +/- 3 points) on top of the owner's base every month, so a
    base change may carry only the part of the ask the clamp cuts off: target = base + (ask
    - cap), and once accepted the allocator's next tilt brings the effective target to
    base + ask, no more (no evidence counted twice). A candidate needs every input the
    formula reads to be measured and an ask beyond the cap.

    For a code strategy (no scored calls) the formula's reach is -4 .. +2 (no Brier term):
    its whole positive ask fits under the cap and is already delivered by the tilt, so it
    gets base proposals only on the downside. That is the formula working, not a switch
    stuck one way; the proposal and the run say so."""

    min_scored: int = 10  # = risk.allocation.MIN_SCORED_PREDICTIONS, when it has calls
    min_closed: int = 10  # = MIN_CLOSED_TRADES
    min_sharpe_days: int = 20  # = MIN_SHARPE_DAYS
    cap: Decimal = Decimal("3")  # = risk.allocation.MAX_TILT_PTS
    step: Decimal = Decimal("0.5")  # targets move in half points


ALLOCATION_BAR = AllocationBar()


def _toward_zero(x: Decimal, step: Decimal) -> Decimal:
    """`x` cut to a whole number of steps, never further from zero than `x`."""
    return (x / step).quantize(Decimal("1"), rounding=ROUND_DOWN) * step


def allocation_candidate(
    row: Any,
    ask: float | None = None,
    bar: AllocationBar = ALLOCATION_BAR,
    *,
    granted: float | Decimal = 0,
    registers_calls: bool | None = None,
) -> dict[str, Any]:
    """From one `Allocator.target_report` row and the formula's unclamped ask
    (`risk.allocation.tilt_ask`): {eligible, why, target, direction, figures}.

    `granted`: the net of the base moves the owner already accepted from this review since
    their last own target or bounds change (`review.granted_moves`). It is taken off the
    part of the ask beyond the cap, so the same evidence is not granted a second time.
    `registers_calls`: whether the strategy registers predictions at all; when it does it
    needs `bar.min_scored` scored ones (None = judge by the scored count, as the allocator
    itself does)."""
    m = row.metrics or {}
    if ask is None:
        from sova.risk.allocation import tilt_ask

        ask = tilt_ask(m)[0] if m else 0.0
    ask_d = Decimal(str(round(float(ask), 4)))
    granted_d = Decimal(str(round(float(granted), 3)))
    scored = int(m.get("scored_predictions") or 0)
    calls = bool(registers_calls) if registers_calls is not None else scored > 0
    figures = {
        "base_pct": float(row.base_pct),
        "min_pct": float(row.min_pct) if row.min_pct is not None else None,
        "max_pct": float(row.max_pct) if row.max_pct is not None else None,
        "tilt_pts": float(row.tilt_pts),
        "ask_pts": float(ask_d),
        "cap_pts": float(bar.cap),
        "granted_pts": float(granted_d),
        "step_pts": 0.0,
        "registers_calls": calls,
        "effective_pct": float(row.effective_pct),
        "scored_predictions": scored,
        "brier": m.get("brier"),
        "closed_trades": int(m.get("closed_trades") or 0),
        "hit_rate": m.get("hit_rate"),
        "sharpe": m.get("sharpe"),
        "sharpe_days": int(m.get("sharpe_days") or 0),
        "drawdown_pct": m.get("drawdown_pct"),
        "rationale": row.rationale,
    }
    out: dict[str, Any] = {"eligible": False, "figures": figures, "target": None, "direction": None}
    why = []
    if row.virtual:
        why.append(f"status {row.status}: an incubating strategy holds a virtual allocation")
    if row.locked:
        why.append("owner-locked bucket")
    if row.min_pct is None or row.max_pct is None:
        why.append("no stored bounds")
    # Calibration counts for a strategy that registers calls, however few are scored yet; a
    # code strategy registers none and is judged on its trades alone (the formula skips
    # Brier for it too).
    if calls and (scored < bar.min_scored or m.get("brier") is None):
        why.append(f"{scored} scored calls (needs {bar.min_scored})")
    if figures["closed_trades"] < bar.min_closed:
        why.append(f"{figures['closed_trades']} closed trades (needs {bar.min_closed})")
    if figures["sharpe_days"] < bar.min_sharpe_days or m.get("sharpe") is None:
        why.append(f"{figures['sharpe_days']} days of realized P&L (needs {bar.min_sharpe_days})")
    if m.get("drawdown_pct") is None:
        # The only term that can only lower the ask: without it the ask is overstated.
        why.append("drawdown not measured (a position without a price, or no closed trade)")
    if abs(ask_d) <= bar.cap:
        why.append(
            f"the formula asks {ask_d:+} points, which the tilt (cap {bar.cap}) already gives "
            "in full: no base change is needed"
        )
    if why:
        out["why"] = "; ".join(why)
        return out
    excess = ask_d - bar.cap if ask_d > 0 else ask_d + bar.cap
    said = (
        f" ({float(granted_d):+g} points of it already granted by accepted review proposals)"
        if granted_d
        else ""
    )
    # The MOVE is rounded, towards zero, on the half-point grid: the base never moves by
    # more than the evidence asks, and a base that is off the grid moves the right way.
    step = _toward_zero(excess - granted_d, bar.step)
    figures["step_pts"] = float(step)
    if step == 0 or (step > 0) != (ask_d > 0):
        out["why"] = (
            f"the formula asks {ask_d:+} points; the part beyond the {bar.cap} cap{said} "
            "leaves less than half a point to move the base by"
            if step == 0
            else f"the formula asks {ask_d:+} points, but {float(granted_d):+g} points were "
            "already granted by accepted review proposals: the base would have to move back, which "
            "is the owner's call, not the review's"
        )
        return out
    lo, hi = Decimal(str(row.min_pct)), Decimal(str(row.max_pct))
    base = Decimal(str(row.base_pct))
    target = min(max(base + step, lo), hi)
    if (target - base) * step <= 0:
        out["why"] = "the owner's bounds leave no room to move the base that way"
        return out
    out.update(
        eligible=True,
        why=f"every input measured and the formula asks {ask_d:+} points, beyond the {bar.cap} "
        f"cap{said}",
        target=float(target),
        direction="increase" if ask_d > 0 else "decrease",
    )
    return out


def effective_after(
    report: list[Any], key: str, new_base: float, budget: float | None
) -> float | None:
    """The effective target the allocator gives `key` once its base is `new_base`: base +
    today's tilt clamped to the bounds, then `Allocator._renormalise`'s own arithmetic when
    the deployed sum passes the budget outside the reserve (scaled down pro rata, `min_pct`
    floors kept while they fit, every value rounded down to 0.001). An estimate in one
    respect: the tilt is today's; the drawdown term is a percentage of the bucket, so a
    smaller base can move the tilt a little."""
    q = Decimal("0.001")

    def down(x: Decimal) -> Decimal:
        return x.quantize(q, rounding=ROUND_DOWN)

    live = [r for r in report if not r.virtual and not r.locked]
    locked = sum(
        (Decimal(str(r.deployable_pct)) for r in report if not r.virtual and r.locked),
        Decimal(0),
    )
    pre: dict[str, Decimal] = {}
    floors: dict[str, Decimal] = {}
    for r in live:
        base = Decimal(str(new_base)) if r.strategy_key == key else Decimal(str(r.base_pct))
        eff = base + Decimal(str(r.tilt_pts))
        if r.min_pct is not None and r.max_pct is not None:
            eff = min(max(eff, Decimal(str(r.min_pct))), Decimal(str(r.max_pct)))
        pre[r.strategy_key] = eff.quantize(q, rounding=ROUND_HALF_UP)
        floors[r.strategy_key] = Decimal(str(r.min_pct)) if r.min_pct is not None else Decimal(0)
    if key not in pre:
        return None
    if budget is None:
        return float(pre[key])
    room = max(Decimal(0), Decimal(str(budget)) - locked)
    for _ in range(4):
        total = sum(pre.values(), Decimal(0))
        if total <= room or total == 0:
            return float(pre[key])
        factor = room / total
        pre = {k: down(max(floors[k], v * factor)) for k, v in pre.items()}
    total = sum(pre.values(), Decimal(0))
    if total > room and total > 0:
        factor = room / total
        pre = {k: down(v * factor) for k, v in pre.items()}
    return float(pre[key])
