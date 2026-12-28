"""Plain words for stored trade reasons (`sova/api/v1/wording.py`, ledger B78). Every input is
a reason a strategy wrote (2026-11 to 2026-12)."""

import pytest

from sova.api.v1 import wording


@pytest.mark.parametrize(
    ("stored", "said"),
    [
        (
            "exit XLV (call eb89c1fe): horizon_end 2026-12-26T22:11+00:00 reached | sizing: close",
            "The call it followed reached its date, Dec 26, 2026.",
        ),
        (
            "exit NVDA (call bc3b548e): NVDA target 131.5 reached (close 165.18500000)",
            "The price reached the call's target of 131.50 (it was 165.19).",
        ),
        (
            "follow theme.analyst call ae0e78ca: BZ=F up -> buy BNO (proxy); confidence 0.45; "
            "1000 USD notional; horizon ends 2020-01-01T22:09+00:00 "
            "| sizing: buy 3.225331441350622% of bucket",
            "Follows a theme call: BZ=F up, 45% likely, by Jan 1, 2020. BNO stands in for BZ=F. "
            "Uses 3.2% of the strategy's money.",
        ),
        (
            "follow agent.daily_picks call 96a94248: XLE up -> buy XLE; confidence 0.30; 1000 USD "
            "notional; horizon ends 2020-12-09T10:00+00:00; entry limit 61.3 on XLE; "
            "stop 60.0 on XLE; target 64.05 on XLE",
            "Follows a daily pick: XLE up, 30% likely, by Dec 9, 2020. "
            "Pay at most 61.30, stop 60, target 64.05.",
        ),
        (
            "flat_by 15:45 ET reached | sizing: close | rejected by: stale_data",
            "Sold before the close, as on every day: it holds nothing overnight. "
            "Refused: its price data was too old.",
        ),
        ("something new at 1.23456789 | sizing: sell", "something new at 1.23."),
        (None, ""),
    ],
)
def test_reasons_read_plainly_and_an_unknown_one_is_only_tidied(stored, said, monkeypatch):
    # The year is left out for this year's dates only: pin "this year" away from the samples.
    real = wording.datetime

    class Later(real):
        @classmethod
        def now(cls, tz=None):
            return real(2031, 1, 1, tzinfo=tz)

    monkeypatch.setattr(wording, "datetime", Later)
    monkeypatch.setitem(wording.CALLERS, "agent.daily_picks", "a daily pick")
    assert wording.reason(stored) == said


def test_claims_coverage_and_names():
    assert (
        wording.claim("ITA moves up 1-3% within 120h (x)") == "ITA moves up 1-3% within 5 days (x)"
    )
    assert wording.claim("within 36h") == "within 36h"
    assert wording.coverage(
        "down call on ADBE: no inverse_map entry (the book is long-only)"
    ).startswith("Not followed: nothing in the list rises when ADBE falls")
    assert wording.coverage("SOXX down -> buy SOXS (inverse)") == (
        "Buys SOXS, which rises when SOXX falls."
    )
    assert (
        wording.title_of("Call follower (learning mode): one", "call_follower") == "Call follower"
    )
    assert wording.title_of(None, None) == "By hand"
