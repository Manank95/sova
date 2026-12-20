"""`sova service install | remove | status | pause | resume`: a cron watchdog that keeps the
host gateway (`sova gateway`: the API and the dashboard on one loopback port) running.

systemd user services are not available on this host (lessons/0014), so the gateway gets
what the worker's fallback has: two crontab lines (`@reboot` and `*/5 * * * *`) that run
`scripts/gateway-watchdog.sh`, which starts `sova gateway --host 127.0.0.1` when none is
alive and does nothing while `data/gateway.paused` exists. The script passes the loopback
bind itself, so an unattended start is never reachable from another machine whatever
`SOVA_API_HOST` says.

Nothing here opens a socket or starts a process: `install` and `remove` only rewrite the
user's crontab (through `Crontab`, injectable, so tests never touch the real one), and
`--dry-run` prints the crontab that would be written.
"""

from __future__ import annotations

import shlex
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from sova.config import REPO_ROOT, Settings, get_settings

SCRIPT = "scripts/gateway-watchdog.sh"
PAUSE_FILENAME = "gateway.paused"
LOG_FILENAME = "gateway.log"
SCHEDULES = ("*/5 * * * *", "@reboot")


class CrontabError(RuntimeError):
    pass


@dataclass
class Crontab:
    """The user's crontab: `read()` its text ('' when there is none), `write(text)` it."""

    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run

    def read(self) -> str:
        try:
            res = self.runner(["crontab", "-l"], capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CrontabError(f"crontab -l could not run: {exc}") from exc
        if res.returncode != 0:
            # "no crontab for <user>" is an empty crontab; anything else is a real error.
            if "no crontab" in (res.stderr or "").lower():
                return ""
            raise CrontabError(f"crontab -l failed: {(res.stderr or '').strip()[:200]}")
        return res.stdout or ""

    def write(self, text: str) -> None:
        try:
            res = self.runner(
                ["crontab", "-"], input=text, capture_output=True, text=True, timeout=30
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise CrontabError(f"crontab - could not run: {exc}") from exc
        if res.returncode != 0:
            raise CrontabError(f"crontab - failed: {(res.stderr or '').strip()[:200]}")


def script_path(repo: Path = REPO_ROOT) -> Path:
    return repo / SCRIPT


def service_dir(settings: Settings | None = None, repo: Path = REPO_ROOT) -> Path:
    """Where the pause file and the log live: the data directory (`SOVA_DATA_DIR`, else
    <repo>/data), a relative value taken from the repository root. The watchdog script
    resolves the same directory the same way, so `pause` and the script agree."""
    from sova.worker.heartbeat import data_dir

    found = data_dir(settings)
    return found if found.is_absolute() else repo / found


def pause_path(settings: Settings | None = None) -> Path:
    return service_dir(settings) / PAUSE_FILENAME


def log_path(settings: Settings | None = None) -> Path:
    return service_dir(settings) / LOG_FILENAME


def entries(repo: Path = REPO_ROOT) -> list[str]:
    """This checkout's two crontab lines. The path is shell-quoted (a checkout under a
    directory with a space) and `%` is escaped: cron reads a bare `%` as a newline."""
    command = shlex.quote(str(script_path(repo))).replace("%", "\\%")
    return [f"{when} {command}" for when in SCHEDULES]


def _others(text: str, repo: Path = REPO_ROOT) -> list[str]:
    """Every crontab line except THIS checkout's own two, compared exactly: another
    checkout's watchdog, a commented-out copy, or a line the owner wrote that merely
    names the script are theirs and stay."""
    ours = set(entries(repo))
    return [line for line in text.splitlines() if line.strip() not in ours]


def installed(text: str, repo: Path = REPO_ROOT) -> list[str]:
    ours = set(entries(repo))
    return [line for line in text.splitlines() if line.strip() in ours]


def with_entries(text: str, repo: Path = REPO_ROOT) -> str:
    """`text` with exactly one pair of watchdog lines for this checkout; every other
    line is kept as it is, in its order."""
    return "\n".join([*_others(text, repo), *entries(repo)]) + "\n"


def without_entries(text: str, repo: Path = REPO_ROOT) -> str:
    kept = _others(text, repo)
    return ("\n".join(kept) + "\n") if kept else ""


def install(
    *,
    crontab: Crontab | None = None,
    repo: Path = REPO_ROOT,
    dry_run: bool = False,
    out: Callable[[str], None] = print,
) -> int:
    script = script_path(repo)
    if not script.is_file():
        out(f"sova service: {script} is missing; nothing installed")
        return 1
    crontab = crontab or Crontab()
    try:
        new = with_entries(crontab.read(), repo)
        if dry_run:
            out("sova service install --dry-run: the crontab would become:")
            out(new.rstrip("\n"))
            return 0
        crontab.write(new)
    except CrontabError as exc:
        out(f"sova service: {exc}")
        return 1
    out("sova service: installed; the crontab now holds:")
    for line in entries(repo):
        out(f"  {line}")
    out(
        "  It starts `sova gateway --host 127.0.0.1` at boot and within 5 minutes of the "
        "gateway stopping. `sova service pause` keeps it stopped; `sova service remove` "
        "takes the lines out."
    )
    return 0


def remove(
    *,
    crontab: Crontab | None = None,
    repo: Path = REPO_ROOT,
    dry_run: bool = False,
    out: Callable[[str], None] = print,
) -> int:
    crontab = crontab or Crontab()
    try:
        new = without_entries(crontab.read(), repo)
        if dry_run:
            out("sova service remove --dry-run: the crontab would become:")
            out(new.rstrip("\n") or "(empty)")
            return 0
        crontab.write(new)
    except CrontabError as exc:
        out(f"sova service: {exc}")
        return 1
    out(
        "sova service: removed the watchdog lines (a running gateway is not stopped: "
        "Ctrl-C or SIGTERM it)"
    )
    return 0


def pause(settings: Settings | None = None, out: Callable[[str], None] = print) -> int:
    path = pause_path(settings)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    out(f"sova service: paused ({path}); the watchdog starts nothing until `sova service resume`")
    return 0


def resume(settings: Settings | None = None, out: Callable[[str], None] = print) -> int:
    pause_path(settings).unlink(missing_ok=True)
    out("sova service: resumed; the watchdog starts the gateway again when none is running")
    return 0


def status(
    *,
    settings: Settings | None = None,
    crontab: Crontab | None = None,
    repo: Path = REPO_ROOT,
    out: Callable[[str], None] = print,
) -> int:
    """Exit 0 when the watchdog is installed and not paused, 1 otherwise."""
    from sova.gateway import live_gateway

    settings = settings or get_settings()
    try:
        lines = installed((crontab or Crontab()).read(), repo)
        cron_error = ""
    except CrontabError as exc:
        lines, cron_error = [], str(exc)
    paused = pause_path(settings).exists()
    gateway = live_gateway(settings)
    out("sova service (cron watchdog for the host gateway)")
    if cron_error:
        out(f"  crontab    unreadable: {cron_error}")
    elif lines:
        out(f"  crontab    installed ({len(lines)} line(s)):")
        for line in lines:
            out(f"             {line}")
    else:
        out("  crontab    NOT installed (`sova service install`)")
    out(
        f"  paused     {'YES: ' + str(pause_path(settings)) if paused else 'no'}"
        + (" (`sova service resume`)" if paused else "")
    )
    if gateway:
        out(f"  gateway    running: pid {gateway.get('pid')} at {gateway.get('url')}")
    else:
        out("  gateway    not running" + ("" if paused or not lines else " (started within 5 min)"))
    out(f"  bind       127.0.0.1 only (set by {SCRIPT}, not by .env)")
    out(f"  log        {log_path(settings)}")
    return 0 if lines and not paused else 1
