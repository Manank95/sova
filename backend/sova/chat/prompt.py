"""What the chat model is sent: the system blocks, the earlier turns, the user's
message with what they are looking at, and each tool result.

Layout, in the order the provider renders it (tools, system, messages):
1. the tool list (stable per user);
2. the `agent.chat` skill, flagged for prompt caching: identical for every turn of
   every user, so after the first call it is read from the cache;
3. a short `viewer` block (who is asking, hidden amounts, plan delay, today's date) and
   the `memories` block (the user's active owner notes for `all` and `chat`, P5 M4).
   Not cached, after the skill's cache breakpoint: they differ per user and per day, and
   a note added or deleted must not cost the cached prefix;
4. earlier turns of the session as plain user / assistant text. Tool output of earlier
   turns is NOT replayed: an assistant answer carries its sources line instead;
5. the user's message, preceded by a labelled `page_context` block when the dashboard
   sent one.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from sova.api.v1.access import Principal, intelligence_delay
from sova.api.v1.schemas import ChatContext, ChatRef
from sova.intelligence import memories
from sova.intelligence.skills import load_skills
from sova.models import ChatMessage

CHAT_SKILL = "agent.chat"
READER_SKILL = "agent.chat_reader"
SKILL_MAX_CHARS = 16000  # the whole skill is sent: nothing in it may be cut (lessons/0018)
SEED_DIR = Path(__file__).resolve().parents[1] / "knowledge" / "seed" / "skills" / "agents"
CONTEXT_MAX_REFS = 12
CITATION = re.compile(r"\[(\d{1,4})\]")
REDACTED = "[redacted key]"
_MARKER_HEAD = REDACTED.split()[0]
# What a pasted credential looks like, most specific first. Each entry is (name, pattern);
# a pattern with a group redacts the group only (the value of `NAME=value`), otherwise
# the whole match. The list errs toward redacting: a false positive costs the user a
# retyped sentence, a miss stores a live key in a table and sends it to a model.
_TOKEN = r"[A-Za-z0-9+/_\-=.~]"
_NAME = r"[A-Za-z0-9_.\-]"  # a run of these is bounded everywhere below (see `assignment`)
_BARE = r"[A-Za-z0-9+/_\-=]"
SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (
        "private key block",
        re.compile(
            r"-----BEGIN [A-Z ]*PRIVATE KEY-----[\s\S]*?(?:-----END [A-Z ]*PRIVATE KEY-----|$)"
        ),
    ),
    ("anthropic key", re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}")),
    ("openai key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_\-]{20,}")),
    ("stripe key", re.compile(r"\b[sr]k_(?:live|test)_[A-Za-z0-9]{10,}")),
    ("google api key", re.compile(r"\bAIza[A-Za-z0-9_\-]{30,}")),
    ("telegram bot token", re.compile(r"\b\d{6,12}:AA[A-Za-z0-9_\-]{30,}")),
    ("aws access key id", re.compile(r"\b(?:AKIA|ASIA|AIDA|AROA)[0-9A-Z]{16}\b")),
    ("bedrock api key", re.compile(r"\bABSK[A-Za-z0-9+/=_\-]{20,}")),
    ("github token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})")),
    ("slack token", re.compile(r"\bxox[abeprs]-[A-Za-z0-9\-]{10,}")),
    (
        # scheme://user:PASSWORD@host - the password only.
        "url userinfo",
        re.compile(r"(?i)\b[a-z][a-z0-9+.\-]{1,20}://[^\s/:@]{1,80}:([^\s/@]{1,200})@"),
    ),
    (
        "bearer token",
        re.compile(r"(?i)\bbearer\s+(" + _TOKEN + r"{16,})"),
    ),
    (
        "jwt",
        re.compile(r"\beyJ[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}\.[A-Za-z0-9_\-]{6,}"),
    ),
    (
        # NAME=value / name: value where the name says what it is (SOVA_API_TOKEN=...,
        # aws_secret_access_key = ..., "password": "..."). The name is at most 40
        # characters either side of the word and starts where no name character precedes
        # it: with unbounded runs this pattern backtracked cubically ("key." x 2000 took
        # ten seconds, and a regex holds the interpreter lock).
        "assignment",
        re.compile(
            r"(?i)(?<![A-Za-z0-9_.\-])" + _NAME + r"{0,40}"
            r"(?:key|token|secret|password|passwd|credential|authorization)"
            + _NAME
            + r"{0,40}[\"']?\s{0,8}[=:]\s{0,8}[\"']?([^\s\"',;]{8,})"
        ),
    ),
    (
        # password=abc1234: a password is often shorter than the 8 characters above.
        "short password",
        re.compile(r"(?i)\b(?:password|passwd|pwd)[\"']?\s{0,4}=\s{0,4}[\"']?([^\s\"',;]{3,})"),
    ),
    (
        # "my password is hunter2-x": a value with a digit or a symbol in it (so "the
        # password is wrong." stays), or any run of 16 or more.
        "password in a sentence",
        re.compile(
            r"(?i)\b(?:password|passwd|passphrase|pwd)\s{1,4}(?:is|was)\s{0,4}:?\s{0,4}[\"']?"
            r"((?=[^\s\"']{0,200}[^A-Za-z\s\"'.,;:!?])[^\s\"']{4,200}|[^\s\"']{16,200})"
        ),
    ),
    (
        # A long random-looking run shortly after one of those words, with no `=`; the
        # value may sit on the next line.
        "token after a credential word",
        re.compile(
            r"(?i)\b(?:key|token|secret|password|authorization)\b[^\n]{0,24}?\n?[ \t]{0,8}"
            r"(?<![A-Za-z0-9+/_\-=.~])(" + _TOKEN + r"{32,})"
        ),
    ),
    (
        # No label at all: 40 or more key-alphabet characters in a row with letters AND
        # digits (an AWS secret key, an exchange API key, a hex digest). `_looks_random`
        # decides, so a URL, a path or a hyphenated slug is left alone.
        "bare high-entropy run",
        re.compile(r"(?<!" + _BARE + r")" + _BARE + r"{40,512}(?!" + _BARE + r")"),
    ),
)
_SEPARATORS = "-_/"


def _looks_random(match: re.Match[str]) -> bool:
    """Whether a bare 40+ character run is a credential and not a URL, a path or a slug.
    Letters and digits both; not part of a URL or a path; and, when it has separators
    (`-`, `_`, `/`), upper and lower case too: `momentum-us-2026-12-20-weekly-review-v2`
    is a name, `wJalrXUtnFEMI/K7MDENG/bPxRfiCY...` is a key."""
    run = match.group(0)
    if not (re.search(r"[A-Za-z]", run) and re.search(r"[0-9]", run)):
        return False
    text = match.string
    start = match.start()
    while start > 0 and not text[start - 1].isspace():
        start -= 1
    word = text[start : match.end()]
    if "://" in word or word.startswith(("/", "www.", "./", "~/")):
        return False
    if any(c in run for c in _SEPARATORS):
        return bool(re.search(r"[a-z]", run) and re.search(r"[A-Z]", run))
    return True


_ONLY_IF = {"bare high-entropy run": _looks_random}


def redact(text: str) -> tuple[str, int]:
    """(text with credential-like values replaced, how many were replaced)."""
    count = 0
    keep = None

    def swap(match: re.Match[str]) -> str:
        nonlocal count
        whole = match.group(0)
        value = match.group(1) if match.groups() else whole
        # Already handled by an earlier pattern: the value is the marker or a piece of
        # it (a value pattern stops at the marker's space: `api_key=[redacted`).
        if value in REDACTED or (not match.groups() and REDACTED in whole):
            return whole
        if keep is not None and not keep(match):
            return whole
        count += 1
        if match.groups():
            start, end = match.start(1) - match.start(0), match.end(1) - match.start(0)
            if value.endswith(_MARKER_HEAD):  # `x:[redacted` + ` key]`: keep the marker whole
                end -= len(_MARKER_HEAD)
            return whole[:start] + REDACTED + whole[end:]
        return REDACTED

    out = text or ""
    for name, pattern in SECRET_PATTERNS:
        keep = _ONLY_IF.get(name)
        out = pattern.sub(swap, out)
    return out, count


def redact_secrets(text: str) -> str:
    """A key pasted into a chat box is not stored and not sent to a model. When anything
    was replaced, the message says so, so the user knows what the model did not see."""
    out, count = redact(text)
    if not count:
        return out
    return (
        f"{out}\n\n[Sova removed {count} credential-like value(s) from this message before "
        "storing it or sending it to a model. If one was real, treat it as exposed in this "
        "browser session and rotate it.]"
    )


def skill_text(session: Session, key: str) -> tuple[str, str | None]:
    """(content, skill_version_id) of the active version; the seed file when the skill
    has not been seeded into this database yet (`sova seed`), with no version id."""
    loaded = load_skills(session, [key], max_chars_per_skill=SKILL_MAX_CHARS)
    if key in loaded.contents:
        return loaded.contents[key], loaded.version_ids.get(key)
    from sova.intelligence.review_policy import strip_markers

    path = SEED_DIR / f"{key.removeprefix('agent.')}.md"
    return strip_markers(path.read_text()), None


def memory_block(session: Session, p: Principal) -> memories.Injected:
    """The user's active owner notes for chat as a labelled block, and their ids for the
    turn's run. With none (or no memory on the plan) the block is present and says so,
    exactly as before memory existed, so the skill's reference to it stays true."""
    if not p.has_memory:
        return memories.Injected(text=memories.EMPTY_CHAT_BLOCK)
    found = memories.inject(session, p.user.id, "chat")
    if found.text:
        return found
    return memories.Injected(
        text=memories.EMPTY_CHAT_BLOCK, left_out=found.left_out, refused=found.refused
    )


def viewer_block(p: Principal, actions: str, now: datetime | None = None) -> str:
    now = now or datetime.now(UTC)
    try:
        delay = intelligence_delay(p)
        delay_text = "none" if delay is None else f"{delay.total_seconds() / 3600:g} hours"
    except (TypeError, ValueError, OverflowError):
        delay_text = "intelligence is not shown to this user"
    name = " ".join(p.user.display_name.split())[:60]
    lines = [
        "<viewer>",
        f"user: {name} ({'owner' if p.is_admin else 'invited'}); plan {p.plan}",
        "amounts: "
        + (
            "HIDDEN for this user: answer in percentages, weights and counts"
            if p.hide_amounts
            else "visible"
        ),
        f"sections: {', '.join(p.sections) or 'none'}",
        f"intelligence delay: {delay_text}",
        f"action tools: {actions}",
        f"today (UTC): {now.date().isoformat()}",
        "</viewer>",
    ]
    return "\n".join(lines)


def context_block(context: ChatContext | None) -> str:
    """What the user is looking at, as a labelled block of a fixed shape: the route and
    up to CONTEXT_MAX_REFS `kind:id` pairs, with anything but plain characters removed
    and credential-like values redacted."""
    if context is None or not (context.route or context.refs):
        return ""

    def clean(value: str, n: int) -> str:
        # Cleaned, then redacted like the message itself: a route can carry a token in
        # its query string, and this block goes to the model.
        return redact(re.sub(r"[^A-Za-z0-9_.:/?=&%\-~ ]", "", value or "")[:n])[0]

    lines = ["<page_context>"]
    if context.route:
        lines.append(f"route: {clean(context.route, 200)}")
    if context.refs:
        pairs = [f"{clean(r.kind, 40)}:{clean(r.id, 100)}" for r in context.refs[:CONTEXT_MAX_REFS]]
        lines.append("on screen: " + ", ".join(pairs))
    lines.append("</page_context>")
    return "\n".join(lines)


# ------------------------------------------------------------------------ citations
class RefBook:
    """Numbers the rows tools return, once per session: the same row keeps its number in
    every turn, so `[7]` in an old answer still means what it meant."""

    def __init__(self, known: list[dict[str, Any]] | None = None):
        self._by_key: dict[tuple[str, str], dict[str, Any]] = {}
        self._by_n: dict[int, dict[str, Any]] = {}
        for item in known or []:
            n = item.get("n")
            if isinstance(n, int) and item.get("kind") and item.get("id"):
                self._keep(dict(item))

    def _keep(self, item: dict[str, Any]) -> None:
        self._by_key[(item["kind"], item["id"])] = item
        self._by_n[item["n"]] = item

    def number(self, refs: list[dict[str, Any]], untrusted: bool) -> list[dict[str, Any]]:
        out = []
        for raw in refs:
            key = (str(raw.get("kind")), str(raw.get("id")))
            found = self._by_key.get(key)
            if found is None:
                found = {
                    "n": max(self._by_n, default=0) + 1,
                    "kind": key[0],
                    "id": key[1],
                    "label": raw.get("label") or "",
                    "untrusted": bool(untrusted),
                    "flagged": bool(raw.get("flagged")),
                }
                self._keep(found)
            elif raw.get("flagged"):
                found["flagged"] = True
            out.append(found)
        return out

    def cited(self, text: str) -> list[dict[str, Any]]:
        """The numbered rows `text` cites, in order of first mention; a number no tool
        gave out is not a citation and is left out."""
        seen: list[int] = []
        for match in CITATION.finditer(text or ""):
            n = int(match.group(1))
            if n in self._by_n and n not in seen:
                seen.append(n)
        return [self._by_n[n] for n in seen]


def for_model(refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Refs as the model sees them: number, kind, id, a short label, the flag."""
    out = []
    for r in refs:
        item = {"n": r["n"], "kind": r["kind"], "id": r["id"]}
        if r.get("label"):
            item["label"] = r["label"]
        if r.get("flagged"):
            item["needs_human_review"] = True
        out.append(item)
    return out


def chat_refs(refs: list[dict[str, Any]]) -> list[ChatRef]:
    return [ChatRef(**{k: v for k, v in r.items() if k in ChatRef.model_fields}) for r in refs]


def sources_line(refs: list[dict[str, Any]]) -> str:
    if not refs:
        return ""
    return "\n(sources: " + "; ".join(f"[{r['n']}] {r['kind']}:{r['id']}" for r in refs) + ")"


# -------------------------------------------------------------------------- history
def history(rows: list[ChatMessage], max_messages: int, max_chars: int) -> list[dict[str, Any]]:
    """Earlier turns, oldest first, newest kept when the budget runs out. A message with
    no text (a turn that failed before it answered) is skipped, and the list always
    starts with a user message."""
    kept: list[dict[str, Any]] = []
    used = 0
    for row in reversed(rows):
        text = (row.content or "").strip()
        if not text or row.status == "running":
            continue
        if row.role == "assistant":
            text += sources_line(row.refs or [])
            if row.status == "cancelled":
                text += "\n(this answer was stopped before it finished)"
        if len(kept) >= max_messages or used + len(text) > max_chars:
            break
        kept.append({"role": row.role, "content": text})
        used += len(text)
    kept.reverse()
    while kept and kept[0]["role"] != "user":
        kept.pop(0)
    return kept


def known_refs(rows: list[ChatMessage]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in rows:
        out += [r for r in row.refs or [] if isinstance(r, dict)]
        for call in row.tool_calls or []:
            out += [r for r in call.get("refs") or [] if isinstance(r, dict)]
    return out
