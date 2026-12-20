"""Tool input as the model streamed it, parsed strictly. Shared by the adapters that
collect a tool call's JSON text themselves (Anthropic, Bedrock)."""

from __future__ import annotations

import json
from typing import Any

from sova.providers.base import ToolCall


def parse_tool_call(call_id: Any, name: Any, raw: str) -> ToolCall:
    """A tool call from the JSON text the model streamed, parsed STRICTLY: text that is
    not one complete JSON object is reported as invalid, never repaired. No input at all
    is the empty object (a tool with no arguments)."""
    arguments: dict[str, Any] | None = None
    invalid = None
    try:
        parsed = json.loads(raw) if raw.strip() else {}
        if isinstance(parsed, dict):
            arguments = parsed
        else:
            invalid = "the tool input is not a JSON object"
    except ValueError:
        invalid = "the tool input is not valid JSON"
    return ToolCall(id=str(call_id), name=str(name), arguments=arguments, raw=raw, invalid=invalid)
