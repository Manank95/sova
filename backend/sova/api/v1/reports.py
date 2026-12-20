"""Reports: the long-form Markdown the strategies write (P5 plan §6.5), behind one small
storage interface so the files can move to object storage without a handler changing.

`ReportStore` has two operations: list what exists, read one of the listed things.
`LocalReportStore` is the only implementation today: the report directories under
`Settings.data_dir` (or the per-strategy directory settings the writers honour).

No path is ever built from request text. A request names a kind, a date, a market and a
variant; those are compared with the fields PARSED from the names the listing itself
produced, and only a listed file is opened. So `..`, an encoded slash or an absolute
path can match nothing. Symbolic links are not followed, and no response carries a
filesystem path (lessons/0028, and `strategies.redact` for the same reason).

The `reports` section opens the area; `report_kinds` on the user's access row says which
kinds (`("*",)` for the owner). A kind that is not granted is refused before anything is
looked up, so the answer does not say whether a report for that date exists.

Report bodies quote fetched headlines and model text: they are returned as Markdown
source for the sanitising viewer (no raw HTML is rendered there) and are never
interpreted here (lessons/0002).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from fastapi import HTTPException

from sova.api.v1.access import Principal
from sova.api.v1.schemas import ReportEntry, ReportIndex, ReportKind, ReportOut
from sova.config import REPO_ROOT, Settings, env_value
from sova.execution import manifest

DATE = r"\d{4}-\d{2}-\d{2}"
DATE_RE = re.compile(rf"^{DATE}$")
TITLE_BYTES = 400
MAX_BYTES = 5_000_000  # a report is tens of kilobytes; anything far larger is not one
_REPO = str(REPO_ROOT)


@dataclass(frozen=True)
class Layout:
    """How one directory's file names read: a pattern with `date` and optionally `tag`,
    `market` and `variant` groups, and what kind and strategy they mean."""

    pattern: re.Pattern[str]
    kind: str  # may contain "{tag}"
    strategy: str | None


# One row per report directory: the core's own, and those the strategies write (`reports:` in
# their strategy.yaml).
LAYOUTS: dict[str, Layout] = {
    # 2026-11-13T0412-fed-holds.md: several a day, told apart by the variant
    "macro-event": Layout(
        re.compile(rf"^(?P<date>{DATE})T(?P<variant>[\w.-]+)$"), "macro_event", None
    ),
    **{
        r.directory: Layout(re.compile(r.pattern), r.kind, m.key)
        for m in manifest.manifests().values()
        for r in m.reports
    },
}
# Any other directory under reports/: the directory names the kind.
GENERIC = re.compile(
    rf"^(?:(?P<market>[A-Z]{{2,10}})-)?(?P<date>{DATE})(?:[.-](?P<variant>[\w.-]+))?$"
)
# The writer's own "what changed since the last one" section, by kind.
CHANGE_HEADINGS = {
    r.kind.replace("{tag}", tag): r.changes_heading
    for m in manifest.manifests().values()
    for r in m.reports
    if r.changes_heading
    for tag in r.changes_in or [""]
}


@dataclass(frozen=True)
class StoredReport:
    """One listed report. `locator` is the store's own handle (a path on local disk, a
    key in a bucket): it never leaves this module."""

    entry: ReportEntry
    locator: str


class ReportStore(Protocol):
    def list(self) -> list[StoredReport]:
        """Every report, newest first."""

    def read(self, report: StoredReport) -> str:
        """The Markdown of a report this store listed."""


def report_id(kind: str, date: str, market: str | None, variant: str | None) -> str:
    """`<kind>/<date>` plus the query that tells two same-day reports apart: exactly the
    path and query of `GET /reports/{kind}/{date}`."""
    query = "&".join(
        f"{name}={value}" for name, value in (("market", market), ("variant", variant)) if value
    )
    return f"{kind}/{date}" + (f"?{query}" if query else "")


class LocalReportStore:
    """Reports as files in directories. `directories` maps a layout name (`macro-event`, a
    `directory` of a strategy.yaml, or any other name for the generic layout) to the
    directory that holds it."""

    def __init__(self, directories: dict[str, Path]):
        self._dirs = dict(directories)

    @staticmethod
    def _title(path: Path, fallback: str) -> str:
        try:
            with path.open("rb") as handle:
                head = handle.read(TITLE_BYTES).decode("utf-8", errors="replace")
        except OSError:
            return fallback
        for line in head.splitlines():
            if line.startswith("#"):
                return line.lstrip("#").strip()[:200] or fallback
        return fallback

    def list(self) -> list[StoredReport]:
        out: list[StoredReport] = []
        for name, directory in sorted(self._dirs.items()):
            layout = LAYOUTS.get(name)
            try:
                files = sorted(directory.iterdir())
            except OSError:
                continue
            for path in files:
                # Regular files only, never through a link: a link could point anywhere.
                if path.suffix != ".md" or path.is_symlink() or not path.is_file():
                    continue
                found = (layout.pattern if layout else GENERIC).match(path.stem)
                if found is None:
                    continue
                parts = found.groupdict()
                kind = (
                    layout.kind.format(tag=parts.get("tag") or "")
                    if layout
                    else re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
                )
                if not kind:
                    continue
                try:
                    stat = path.stat()
                except OSError:
                    continue
                market, variant = parts.get("market"), parts.get("variant")
                out.append(
                    StoredReport(
                        entry=ReportEntry(
                            id=report_id(kind, parts["date"], market, variant),
                            kind=kind,
                            date=parts["date"],
                            market=market,
                            variant=variant,
                            title=self._title(path, path.stem),
                            strategy=layout.strategy if layout else None,
                            size_bytes=stat.st_size,
                            too_large=stat.st_size > MAX_BYTES,
                            modified_at=datetime.fromtimestamp(stat.st_mtime, tz=UTC),
                        ),
                        locator=str(path),
                    )
                )
        out.sort(
            key=lambda r: (r.entry.date, r.entry.kind, r.entry.market or "", r.entry.variant or ""),
            reverse=True,
        )
        return out

    def read(self, report: StoredReport) -> str:
        path = Path(report.locator)
        # The locator came from `list()`; check again that it is still a plain file
        # directly inside one of this store's directories.
        inside = any(path.parent == directory for directory in self._dirs.values())
        if not inside or path.is_symlink() or not path.is_file():
            raise HTTPException(status_code=404, detail="no such report")
        if path.stat().st_size > MAX_BYTES:
            raise HTTPException(status_code=413, detail="this report is too large to show")
        return path.read_text(encoding="utf-8", errors="replace")


def local_store(settings: Settings) -> LocalReportStore:
    """The report directories: everything under `<data dir>/reports`, with the writers'
    own directory settings on top (`moved_by:` of a report in strategy.yaml)."""
    from sova.worker import heartbeat as hb

    root = Path(hb.data_dir(settings)) / "reports"
    directories: dict[str, Path] = {}
    try:
        for child in sorted(root.iterdir()):
            if child.is_dir() and not child.is_symlink():
                directories[child.name] = child
    except OSError:
        pass
    for m in manifest.manifests().values():
        for r in m.reports:
            configured = env_value(r.moved_by) if r.moved_by else ""
            if configured:
                directories[r.directory] = Path(configured)
    return LocalReportStore(directories)


# --------------------------------------------------------------------------- access
def _may_read(p: Principal, kind: str) -> bool:
    return "*" in p.report_kinds or kind in p.report_kinds


# Kinds the layouts above can produce, whether or not a report of each exists yet.
KNOWN_KINDS = frozenset(
    {
        "macro_event",
        *(kind for m in manifest.manifests().values() for r in m.reports for kind in r.kinds),
    }
)


def known_kinds(settings: Settings) -> set[str]:
    """Report kinds an access row may name: the writers' kinds plus any kind a report
    directory on disk currently produces."""
    return set(KNOWN_KINDS) | {r.entry.kind for r in local_store(settings).list()}


def visible_reports(p: Principal, store: ReportStore) -> list[StoredReport]:
    return [r for r in store.list() if _may_read(p, r.entry.kind)]


def index(
    p: Principal,
    store: ReportStore,
    kind: str | None = None,
    strategy: str | None = None,
) -> ReportIndex:
    """Every report this caller may read, newest first; `kind` and `strategy` narrow the
    items, never the `kinds` summary (so a filter can be offered for each)."""
    reports = visible_reports(p, store)
    if strategy is not None:
        reports = [r for r in reports if r.entry.strategy == strategy]
    kinds: dict[str, ReportKind] = {}
    for r in reports:
        if r.entry.variant or r.entry.too_large:
            continue
        row = kinds.get(r.entry.kind)
        if row is None:
            kinds[r.entry.kind] = ReportKind(
                kind=r.entry.kind, count=1, latest_date=r.entry.date, strategy=r.entry.strategy
            )
        else:
            row.count += 1
    items = [r.entry for r in reports if kind is None or r.entry.kind == kind]
    return ReportIndex(kinds=sorted(kinds.values(), key=lambda k: k.kind), items=items)


def _changes(kind: str, markdown: str) -> tuple[list[str], str | None]:
    """The lines of the writer's own change section, if this kind has one."""
    heading = CHANGE_HEADINGS.get(kind)
    if heading is None:
        return [], None
    lines: list[str] = []
    inside = False
    for line in markdown.splitlines():
        if line.startswith("## "):
            if inside:
                break
            inside = line[3:].strip() == heading
            continue
        if inside and line.strip():
            lines.append(line.strip())
    return (lines, heading) if lines else ([], None)


def _clean(markdown: str) -> str:
    """The body with the host's layout taken out, should a writer ever print a path."""
    text = markdown.replace(_REPO + "/", "").replace(_REPO, ".")
    # A home directory at the start of a path only: "/home/" inside a quoted URL stays.
    return re.sub(r"(?<![\w.:/-])(?:/local)?/home/[^/\s]+", "~", text)


def read(
    p: Principal,
    store: ReportStore,
    kind: str,
    date: str,
    market: str | None = None,
    variant: str | None = None,
) -> ReportOut:
    """One report. Without `variant`: the scheduled report of that kind, date and market,
    or, where every report of the day is a variant (macro-event runs), the day's last."""
    if not _may_read(p, kind):
        raise HTTPException(status_code=403, detail=f"report kind '{kind}' is not granted")
    if not DATE_RE.match(date or ""):
        raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
    market = (market or "").strip().upper() or None
    variant = (variant or "").strip() or None
    same_kind = [r for r in visible_reports(p, store) if r.entry.kind == kind]
    of_day = [
        r
        for r in same_kind
        if r.entry.date == date and (market is None or r.entry.market == market)
    ]
    if variant is not None:
        chosen = [r for r in of_day if r.entry.variant == variant]
    else:
        chosen = [r for r in of_day if r.entry.variant is None] or sorted(
            of_day, key=lambda r: r.entry.variant or ""
        )[-1:]
    if not chosen:
        raise HTTPException(status_code=404, detail="no such report")
    markets = {r.entry.market for r in chosen}
    if len(markets) > 1:
        raise HTTPException(
            status_code=400,
            detail="give market: one of " + ", ".join(sorted(m for m in markets if m)),
        )
    report = chosen[0]
    # Neighbours: the scheduled reports of the same kind and market.
    dates = sorted(
        {
            r.entry.date
            for r in same_kind
            if r.entry.market == report.entry.market
            and r.entry.variant is None
            and not r.entry.too_large  # previous / next never lead to a report we refuse
        }
    )
    earlier = [d for d in dates if d < report.entry.date]
    later = [d for d in dates if d > report.entry.date]
    markdown = _clean(store.read(report))
    changes, heading = _changes(kind, markdown)
    return ReportOut(
        **report.entry.model_dump(),
        markdown=markdown,
        previous_date=earlier[-1] if earlier else None,
        next_date=later[0] if later else None,
        changes=changes,
        changes_from=heading,
    )
