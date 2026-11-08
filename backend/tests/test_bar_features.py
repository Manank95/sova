"""S7 step 1 (2026-11-08): the pure bar features and the daily-bar horizon helpers live in
shared modules, so strategies and the macro-event SOP share them and the SOP imports no
strategy module."""

from __future__ import annotations

from pathlib import Path

import pytest

from sova.intelligence import bar_features, macro_event


def test_macro_event_does_not_import_a_strategy_module():
    source = Path(macro_event.__file__).read_text()
    assert "sova.strategies" not in source


def test_pct_change_and_mean():
    assert bar_features.pct_change(110, 100) == pytest.approx(10.0)
    assert bar_features.pct_change(5, 0) == 0.0
    assert bar_features.mean([1.0, 2.0, 3.0]) == 2.0 and bar_features.mean([]) is None
