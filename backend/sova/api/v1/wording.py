"""Trade reasons, claims and names in plain words, for the screens (ledger B78).

A strategy writes its reason for the record: keys, ISO times, eight decimals. That text is
part of the audit trail and is never changed; these functions say the same thing for a reader
when a row is sent. A reason no pattern knows passes through with only its figures and times
tidied, so a new strategy is never misquoted. The audit drawer has the recorded text beside it.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from datetime import datetime
from functools import lru_cache

from sova.execution import manifest

_ISO = r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:\+00:00|Z)?"
_NUM = r"[\d.]*\d"

CHECKS = {
    "stale_data": "its price data was too old",
    "liquidity": "too little of it trades",
    "strategy_bucket": "the strategy has no room left in its money",
    "strategy_bucket_headroom": "the strategy has no room left in its money",
    "position_available": "there was nothing to sell",
    "price_available": "there was no price for it",
    "sizing": "the order would have been too small",
}


CALLERS = {
    "research.synthesizer": "a research call",
    "theme.analyst": "a theme call",
    **{
        key: agent.a_call_of_it
        for m in manifest.manifests().values()
        for key, agent in m.agents.items()
        if agent.a_call_of_it
    },
}


def day(iso: str) -> str:
    """ "2026-12-26T22:11+00:00" -> "Dec 26"; the year when it is not this one."""
    try:
        at = datetime.fromisoformat(iso.replace("Z", "+00:00"))
    except ValueError:
        return iso
    year = "" if at.year == datetime.now(at.tzinfo).year else f", {at.year}"
    return f"{at:%b} {at.day}{year}"


def number(text: str) -> str:
    """ "165.18500000" -> "165.19", "0.02184512" -> "0.0218", "1000" -> "1,000"."""
    value = float(text)
    if value == int(value):
        return f"{int(value):,}"
    return f"{value:,.2f}" if abs(value) >= 1 else f"{value:.4g}"


def chance(text: str) -> str:
    return f"{float(text) * 100:.0f}% likely"


def title_of(name: str | None, key: str | None) -> str:
    """The title part of a stored name: "Call follower (learning mode): one small ..." is
    "Call follower" (the dashboard's `strategyTitle` does the same)."""
    head = re.split(r"\s*[(:]", name or "", maxsplit=1)[0].strip()
    return head or (key or "").replace("_", " ").replace(".", " ").strip().capitalize() or "By hand"


def refusals(checks: list[str]) -> str:
    return " and ".join(dict.fromkeys(CHECKS.get(c, c.replace("_", " ")) for c in checks))


def claim(text: str | None) -> str:
    """A call's claim with its horizon in days: "within 120h" -> "within 5 days"."""

    def days(m: re.Match) -> str:
        hours = int(m[1])
        if hours % 24 or hours < 48:
            return m[0]
        return f"within {hours // 24} days"

    return re.sub(r"\bwithin (\d+)\s?h\b", days, text or "")


def _follow(m: re.Match) -> str:
    what, direction, bought, via = m["what"], m["dir"], m["bought"], m["via"]
    out = f"Follows {CALLERS.get(m['agent'], 'a call')}: {what} {direction}, "
    out += f"{chance(m['conf'])}, by {day(m['end'])}."
    if via == "proxy":
        out += f" {bought} stands in for {what}."
    elif via == "inverse":
        out += f" {bought} rises when {what} falls."
    levels = {
        label: number(found[1])
        for label, word in (("Pay at most", "entry limit"), ("stop", "stop"), ("target", "target"))
        if (found := re.search(rf"; {word} ({_NUM}) on ", m["rest"] or ""))
    }
    if levels:
        said = ", ".join(f"{label} {value}" for label, value in levels.items())
        out += f" {said[0].upper()}{said[1:]}."
    return out


def _momentum_buy(m: re.Match) -> str:
    return (
        f"Ranks {m['rank']} of {m['of']} by its rise over the past year ({m['score']}), and "
        f"{m['index']} is above its 200-day average."
    )


# The first pattern that fits the whole reason wins.
_REASONS: tuple[tuple[str, Callable[[re.Match], str]], ...] = (
    (
        r"follow (?P<agent>\S+) call \w+: (?P<what>.+?) (?P<dir>up|down) -> buy (?P<bought>\S+?)"
        rf"(?: \((?P<via>proxy|inverse)\))?; confidence (?P<conf>{_NUM}); .*?"
        rf"horizon ends (?P<end>{_ISO})(?P<rest>.*)",
        _follow,
    ),
    (
        rf"exit \S+(?: \(call \w+\))?: horizon_end (?P<end>{_ISO}) (?:reached|passed)",
        lambda m: f"The call it followed reached its date, {day(m['end'])}.",
    ),
    (
        rf"exit \S+(?: \(call \w+\))?: \S+ (?P<kind>stop|target) (?P<at>{_NUM}) reached "
        rf"\(\w+ (?P<now>{_NUM})\)",
        lambda m: (
            f"The price reached the call's {m['kind']} of {number(m['at'])} "
            f"(it was {number(m['now'])})."
        ),
    ),
    (
        rf"exit \S+: stop: close (?P<now>{_NUM}) <= entry (?P<entry>{_NUM}) - (?P<pct>{_NUM})%",
        lambda m: (
            f"It fell {number(m['pct'])}% below the {number(m['entry'])} paid "
            f"(it was {number(m['now'])})."
        ),
    ),
    (
        r"exit \S+(?: \(call \w+\))?: prediction (?:\w+ )?(?P<how>invalidated|withdrawn)",
        lambda m: f"The call it followed was {m['how']}.",
    ),
    (
        r"exit \S+(?: \(call \w+\))?: max_holding_sessions (?P<n>\d+) reached \(\d+\)",
        lambda m: f"Held for {m['n']} trading days, the longest it may be.",
    ),
    (
        r"exit \S+: no open call tracks this position \(sweep\)",
        lambda m: "No open call stands behind this position any more.",
    ),
    (
        r"(?:engine flatten: )?flat_by [\d:]+(?: ET reached)?",
        lambda m: "Sold before the close, as on every day: it holds nothing overnight.",
    ),
    (r"engine flatten: owner flatten.*", lambda m: "You closed all its positions."),
    (
        rf"12-1 momentum (?P<score>[+-]{_NUM}%), rank (?P<rank>\d+)/(?P<of>\d+); "
        rf"(?P<index>\S+) {_NUM} >= 200d SMA .*",
        _momentum_buy,
    ),
    (
        rf"left top-(?P<n>\d+): 12-1 momentum (?P<score>[+-]{_NUM}%)",
        lambda m: f"No longer among the {m['n']} that rose most over the past year ({m['score']}).",
    ),
    (
        rf"12w (?P<a>[+-]{_NUM}%) / 4w (?P<b>[+-]{_NUM}%) breached the -(?P<x>{_NUM}%) exit .*",
        lambda m: f"Its rise has ended: {m['a']} over 12 weeks but {m['b']} over 4.",
    ),
    (
        rf"(?:enter|re-size): 12w (?P<a>[+-]{_NUM}%) / 4w (?P<b>[+-]{_NUM}%), "
        r"rank (?P<rank>\d+)/(?P<of>\d+).*",
        lambda m: (
            f"Rising: {m['a']} over 12 weeks and {m['b']} over 4, number {m['rank']} of {m['of']}."
        ),
    ),
)


@lru_cache(maxsize=1)
def _compiled() -> tuple[tuple[re.Pattern[str], Callable[[re.Match], str]], ...]:
    """The reasons above, then those the strategies bring (`wording:` in strategy.yaml)."""
    known = [(re.compile(pattern, re.S), say) for pattern, say in _REASONS]
    for m in manifest.manifests().values():
        if m.wording:
            try:
                own = manifest.extension(m, m.wording)
                known += [(re.compile(pattern, re.S), say) for pattern, say in own]
            except Exception as exc:  # its reasons are then shown as they were written
                manifest.fault(m.key, f"its wording cannot be used: {exc}", out=False)
    return tuple(known)


_SIZE = re.compile(rf"(?P<what>buy|rebalance to) (?P<pct>{_NUM})% of bucket")
_EXPIRED = re.compile(r"expired unsubmitted after (\d+) days")


def _tidy(text: str) -> str:
    text = re.sub(_ISO, lambda m: day(m[0]), text)
    return re.sub(r"\d+\.\d{3,}", lambda m: number(m[0]), text)


def reason(text: str | None) -> str:
    """A decision's stored reason ("<why> | sizing: <how much> | rejected by: <checks>")."""
    if not text:
        return ""
    why, _, how = text.partition(" | sizing: ")
    out = _tidy(why.strip())
    for pattern, say in _compiled():
        if m := pattern.fullmatch(why.strip()):
            out = say(m)
            break
    if out[-1:] not in ".!?":
        out += "."
    if m := _SIZE.search(how):
        verb = "Uses" if m["what"] == "buy" else "Brings it to"
        out += f" {verb} {float(m['pct']):.1f}% of the strategy's money."
    if m := _EXPIRED.search(how):
        out += f" The order was never sent and lapsed after {m[1]} days."
    if "rejected by: " in how:
        checks = [c.strip() for c in how.split("rejected by: ", 1)[1].split(",")]
        out += f" Refused: {refusals(checks)}."
    return out


def coverage(text: str | None) -> str:
    """Why the call follower can or cannot act on a call (`call_follower.express`)."""
    text = text or ""
    if m := re.fullmatch(r"down call on (.+?): no inverse_map entry .*", text):
        return f"Not followed: nothing in the list rises when {m[1]} falls, and it only buys."
    if m := re.fullmatch(r"entity '(.+)' has no entity_proxy mapping", text):
        return f"Not followed: no fund is chosen to stand in for {m[1]}."
    if m := re.fullmatch(r"(.+) is an? (.+) with no proxy_map entry", text):
        return f"Not followed: {m[1]} cannot be bought here, and no fund stands in for it."
    if m := re.fullmatch(r"(.+?) (up|down) -> buy (\S+?)(?: \((proxy|inverse)\))?", text):
        how = {
            "proxy": f", which stands in for {m[1]}",
            "inverse": f", which rises when {m[1]} falls",
        }.get(m[4] or "", "")
        return f"Buys {m[3]}{how}."
    return text
