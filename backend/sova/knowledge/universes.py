"""Named symbol lists: the seed pack's `universes.yaml` and those a strategy brings in its folder
(`universes:` in strategy.yaml)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from sova.execution import manifest

PATH = Path(__file__).resolve().parent / "seed" / "universes.yaml"


def _read(path: Path) -> dict[str, dict[str, Any]]:
    if not path.is_file():
        return {}
    return dict((yaml.safe_load(path.read_text()) or {}).get("universes") or {})


def load() -> dict[str, dict[str, Any]]:
    """Every list by name. A strategy adds lists; it cannot change one that is there."""
    found = _read(PATH)
    for m in manifest.manifests().values():
        if not m.universes:
            continue
        try:
            own = _read(m.path(m.universes))
        except (OSError, ValueError, yaml.YAMLError) as exc:
            manifest.fault(m.key, f"{m.universes} cannot be read: {exc}", out=False)
            continue
        for name, spec in own.items():
            if name in found:
                manifest.fault(m.key, f"the universe {name} already exists", out=False)
            else:
                found[name] = spec
    return found
