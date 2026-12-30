"""Strategy registry: code classes by key, and the matching `strategies` rows.

Strategies register with `@register`; `sova.strategies` imports every strategy folder
(sova/execution/manifest.py) so `load_strategy()` sees them. A new strategy row always starts
at status `'backtest'` (design §3 incubation) — promotion is an owner action.
"""

from __future__ import annotations

import importlib
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from sova.execution import manifest
from sova.execution.strategy import StrategyProtocol, validate_strategy_class
from sova.models import Strategy
from sova.services import audit

STRATEGIES: dict[str, type] = {}
_DISCOVERED = False


def register(cls: type) -> type:
    """Class decorator. A class in a strategy folder registers under that folder's name only
    (a copied folder keeps the key it was copied from), and not at all when the folder is
    switched off or was refused and its code is only imported by another strategy."""
    validate_strategy_class(cls)
    if cls.__module__.startswith("sova.strategies."):
        folder = cls.__module__.split(".")[2]
        if cls.key != folder:
            raise ValueError(f'the class in the folder {folder} says key = "{cls.key}"')
        if folder not in manifest.manifests():
            return cls
    existing = STRATEGIES.get(cls.key)
    if existing is not None and existing is not cls:
        raise ValueError(f"strategy key {cls.key!r} already registered by {existing.__name__}")
    STRATEGIES[cls.key] = cls
    return cls


def _discover() -> None:
    global _DISCOVERED
    if not _DISCOVERED:
        importlib.import_module("sova.execution.yardsticks")
        importlib.import_module("sova.strategies")
        _DISCOVERED = True


def available() -> dict[str, type]:
    _discover()
    return dict(STRATEGIES)


def load_strategy(key: str) -> StrategyProtocol:
    _discover()
    cls = STRATEGIES.get(key)
    if cls is None:
        raise KeyError(f"unknown strategy {key!r}; registered: {sorted(STRATEGIES)}")
    return cls()


def ensure_strategy_row(
    session: Session, cls: type, config: dict[str, Any] | None = None
) -> Strategy:
    """Find or create the `strategies` row for a strategy class. Missing config keys
    are filled from the class defaults; owner-edited values are never overwritten."""
    validate_strategy_class(cls)
    defaults = dict(getattr(cls, "default_config", {}) or {})
    row = session.execute(select(Strategy).where(Strategy.key == cls.key)).scalar_one_or_none()
    if row is None:
        row = Strategy(
            key=cls.key,
            name=getattr(cls, "name", "") or cls.key,
            family=cls.family,
            markets=list(getattr(cls, "markets", []) or []),
            status="backtest",
            config={**defaults, **(config or {})},
            is_custom=bool(getattr(cls, "is_custom", False)),
        )
        session.add(row)
        session.flush()
        audit.record(
            session,
            actor_kind="system",
            actor_id="execution.registry",
            action="strategy.created",
            object_type="strategy",
            object_id=str(row.id),
            after={"key": row.key, "family": row.family, "status": row.status},
        )
        return row
    merged = {**defaults, **row.config, **(config or {})}
    if merged != row.config:
        row.config = merged
        session.flush()
    return row
