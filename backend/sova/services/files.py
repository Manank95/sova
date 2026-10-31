"""Small file helpers shared by the report writers and the heartbeat.

`atomic_write_text` writes to `<name>.tmp` in the same directory and `os.replace`s it over
the target, so a reader never sees a half-written file and - because rename only needs
write permission on the DIRECTORY - a file left behind by a previous owner (the compose
worker ran as root before 2026-10-31) is replaced instead of failing with EACCES.
"""

from __future__ import annotations

import os
from pathlib import Path


def atomic_write_text(path: Path, text: str, encoding: str = "utf-8") -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding=encoding)
    os.replace(tmp, path)
    return path
