"""The no-tools document reader (docs/research/skill-repos-2026-11.md, port 3).

The model that holds tools never reads a raw document. A report body goes to a second
model call that has NO tools and can only return a small, validated JSON object; that
object, cut to its limits in code, is what the tool-holding model receives. An
instruction planted in a report can at worst bend a few findings; it cannot reach a
tool. The findings are still treated as untrusted data by the turn's policy.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from pydantic import BaseModel, Field

from sova.intelligence.llm_json import StructuredOutputError, call_structured, failed_call_usage
from sova.providers.base import LLMRefusal

log = logging.getLogger(__name__)

UNREADABLE = "the report could not be read into findings"
# `</document`, in any letter case and with spaces, cannot close the block it sits in.
CLOSING_TAG = re.compile(r"<\s*/\s*(document)", re.IGNORECASE)
MAX_FINDINGS = 8
MAX_FIGURES = 12
FINDING_CHARS = 240


class Figure(BaseModel):
    label: str = ""
    value: str = ""


class ReaderReply(BaseModel):
    answered: bool = True
    findings: list[str] = Field(default_factory=list)
    figures: list[Figure] = Field(default_factory=list)
    instruction_like_text: bool = False


def _clip(text: Any, n: int) -> str:
    text = " ".join(str(text or "").split())
    return text if len(text) <= n else text[: n - 1] + "…"


def read_document(
    llm: Any,
    skill: str,
    question: str,
    document: str,
    *,
    model: str | None,
    max_tokens: int,
) -> tuple[dict[str, Any] | None, dict[str, dict[str, int]], str | None]:
    """(findings as a plain dict or None, usage by model, error in plain words). The
    reply is validated against `ReaderReply` and then cut to the limits here, whatever
    the model returned."""
    user = (
        f"Question: {_clip(question, 400)}\n\n<document>\n"
        + CLOSING_TAG.sub(r"<\\/\1", document)
        + "\n</document>"
    )
    try:
        result = call_structured(
            llm, ReaderReply, [skill], user, model=model, max_tokens=max_tokens
        )
    except (StructuredOutputError, LLMRefusal) as exc:
        return None, failed_call_usage(exc), UNREADABLE
    except Exception as exc:
        # The provider itself failed (an outage, a rejected request). The turn goes on:
        # the tool-holding model is told the document could not be read, in one fixed
        # sentence, and whatever tokens the provider reported before failing are kept.
        log.warning("chat reader call failed: %s", type(exc).__name__)
        return None, failed_call_usage(exc), UNREADABLE
    reply: ReaderReply = result.data
    data = {
        "answered": bool(reply.answered),
        "findings": [_clip(f, FINDING_CHARS) for f in reply.findings[:MAX_FINDINGS]],
        "figures": [
            {"label": _clip(f.label, 80), "value": _clip(f.value, 60)}
            for f in reply.figures[:MAX_FIGURES]
        ],
        "instruction_like_text": bool(reply.instruction_like_text),
    }
    return data, result.usage_by_model, None
