"""A direction override in a model-written theme title must not reorder the merge
summary the owner reads before a merge that cannot be undone (lessons/0029)."""

from sova.api.v1.proposals import strip_bidi


def test_direction_controls_are_dropped_from_titles():
    hostile = "\u202eB eman\u202c \u2067x\u2069 \u200fy\u200e"
    assert strip_bidi(hostile) == "B eman x y"
    assert strip_bidi("Hormuz crude premium") == "Hormuz crude premium"
