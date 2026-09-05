"""Per-source request budgets. Free tiers are quota-bound (e.g. marketaux
100/day, Massive 5/min); a budget lets the fallback chain skip a source
that is exhausted instead of burning calls into 429s.

In-process only for now: the worker is a single process. A DB-backed budget
is a drop-in later if we scale out."""

import threading
import time
from dataclasses import dataclass, field


@dataclass
class RateBudget:
    name: str
    per_minute: int | None = None
    per_day: int | None = None
    _minute: list[float] = field(default_factory=list, repr=False)
    _day: list[float] = field(default_factory=list, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def _prune(self, now: float) -> None:
        self._minute = [t for t in self._minute if now - t < 60]
        self._day = [t for t in self._day if now - t < 86400]

    def available(self) -> bool:
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if self.per_minute is not None and len(self._minute) >= self.per_minute:
                return False
            if self.per_day is not None and len(self._day) >= self.per_day:
                return False
            return True

    def consume(self) -> None:
        """Record one call. Raises BudgetExhausted if none remain."""
        with self._lock:
            now = time.monotonic()
            self._prune(now)
            if self.per_minute is not None and len(self._minute) >= self.per_minute:
                raise BudgetExhausted(f"{self.name}: per-minute budget exhausted")
            if self.per_day is not None and len(self._day) >= self.per_day:
                raise BudgetExhausted(f"{self.name}: per-day budget exhausted")
            self._minute.append(now)
            self._day.append(now)

    def remaining_today(self) -> int | None:
        if self.per_day is None:
            return None
        with self._lock:
            self._prune(time.monotonic())
            return self.per_day - len(self._day)


class BudgetExhausted(RuntimeError):
    pass
