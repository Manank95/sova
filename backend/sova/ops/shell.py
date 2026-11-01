"""Thin subprocess wrapper for the operator commands: every external call (docker, uv, pnpm,
alembic) goes through `run`, so tests inject a fake and nothing shells out."""

from __future__ import annotations

import os
import shutil
import subprocess
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CmdResult:
    argv: list[str]
    returncode: int
    stdout: str = ""
    stderr: str = ""
    error: str | None = None  # the command could not even start (missing binary, timeout)

    @property
    def ok(self) -> bool:
        return self.error is None and self.returncode == 0

    @property
    def first_line(self) -> str:
        for stream in (self.stdout, self.stderr):
            for line in stream.splitlines():
                if line.strip():
                    return line.strip()
        return self.error or ""


@dataclass
class Shell:
    """`run(argv)` with a cwd, a timeout and extra environment; `which(name)`."""

    env: Mapping[str, str] = field(default_factory=lambda: dict(os.environ))
    runner: Callable[..., subprocess.CompletedProcess] = subprocess.run

    def which(self, name: str) -> str | None:
        return shutil.which(name, path=self.env.get("PATH"))

    def which_outside(self, name: str, prefix: Path) -> str | None:
        """`which`, ignoring PATH entries under `prefix` (the running venv's bin, which
        `uv run` prepends - so the doctor finds the launcher, not the venv's own `sova`)."""
        root = Path(prefix).resolve()
        kept = []
        for entry in (self.env.get("PATH") or "").split(os.pathsep):
            if not entry:
                continue
            try:
                if Path(entry).resolve().is_relative_to(root):
                    continue
            except OSError:
                continue
            kept.append(entry)
        return shutil.which(name, path=os.pathsep.join(kept))

    def run(
        self,
        argv: list[str],
        *,
        cwd: Path | str | None = None,
        timeout: float = 600,
        extra_env: Mapping[str, str] | None = None,
        stream: bool = False,
    ) -> CmdResult:
        """Run `argv`; `stream=True` lets the child write to our stdout/stderr (long steps the
        operator wants to watch: docker pulls, pnpm build) instead of capturing."""
        env = dict(self.env)
        if extra_env:
            env.update(extra_env)
        try:
            res = self.runner(
                list(argv),
                cwd=str(cwd) if cwd else None,
                env=env,
                timeout=timeout,
                capture_output=not stream,
                text=True,
            )
        except FileNotFoundError:
            return CmdResult(list(argv), 127, error=f"{argv[0]}: not found")
        except subprocess.TimeoutExpired:
            return CmdResult(list(argv), 124, error=f"{argv[0]}: timed out after {timeout:.0f}s")
        except OSError as exc:
            return CmdResult(list(argv), 126, error=f"{argv[0]}: {exc}")
        return CmdResult(
            list(argv),
            int(res.returncode),
            stdout=res.stdout or "" if not stream else "",
            stderr=res.stderr or "" if not stream else "",
        )

    def version(self, argv: list[str]) -> str | None:
        """First output line of `argv` (e.g. `docker --version`), or None when it fails."""
        res = self.run(argv, timeout=30)
        return res.first_line or None if res.ok else None
