"""Claude model ids in the two dialects Sova talks: the Anthropic API ("claude-haiku-5-5")
and Bedrock Converse ("us.anthropic.claude-haiku-5-5",
"us.anthropic.claude-haiku-4-5-20251001-v1:0").

THE RULE (docs/operations.md "LLM providers"): a model id is stored and passed around in
whatever dialect it was typed in - `agents.default_model` may hold either - and is translated
at the provider boundary, so an override set while on Bedrock keeps working on Anthropic and
the other way round:

- to Anthropic: drop the geo prefix ("us.", "global.", ...), the "anthropic." vendor prefix
  and Bedrock's "-vN[:M]" version suffix. An id that is not a Claude model after that (Nova,
  Titan, an Ollama tag) cannot run on the Anthropic API and is REFUSED with a message that
  names the fix - it is never silently swapped for another model.
- to Bedrock: only bare first-party ids ("claude-...") are touched; they get "anthropic."
  and the geo prefix of the configured Bedrock model (`like`), and the pre-4.6 models that
  Bedrock only serves under a dated, versioned id get that id. Everything else (Nova, an ARN,
  an id that already has a vendor prefix) passes through unchanged.

Pure functions, no I/O; the cost ledger prices whichever id the answering provider reports.
"""

from __future__ import annotations

import re

# Same list as intelligence.cost.GEO_PREFIXES (kept separate: providers do not import the
# intelligence layer).
GEO_PREFIXES = ("us.", "eu.", "apac.", "global.", "jp.", "au.", "us-gov.")
_BEDROCK_VERSION_SUFFIX = re.compile(r"-v\d+(?::\d+)?$")

# First-party alias -> the dated id Bedrock Converse serves it under (models released
# before Bedrock dropped ARN-versioned ids). Haiku 4.5 is the one Sova uses (the Bedrock
# entitlement fallback, config.bedrock_fallback_model_id); the other two are from the
# Anthropic model table and UNVERIFIED against this account's Bedrock catalogue.
BEDROCK_DATED_IDS: dict[str, str] = {
    "claude-haiku-4-5": "claude-haiku-4-5-20251001-v1:0",
    "claude-haiku-4-5-20251001": "claude-haiku-4-5-20251001-v1:0",
    "claude-sonnet-4-5": "claude-sonnet-4-5-20250929-v1:0",
    "claude-sonnet-4-5-20250929": "claude-sonnet-4-5-20250929-v1:0",
    "claude-opus-4-5": "claude-opus-4-5-20251101-v1:0",
    "claude-opus-4-5-20251101": "claude-opus-4-5-20251101-v1:0",
}


class UnsupportedModelError(ValueError):
    """The model id cannot be served by the selected provider (a configuration error:
    never retried, never sent to the backup provider)."""


def _strip_geo(model_id: str) -> tuple[str, str]:
    for geo in GEO_PREFIXES:
        if model_id.startswith(geo):
            return geo, model_id[len(geo) :]
    return "", model_id


def geo_prefix(model_id: str | None) -> str:
    """'us.' for 'us.anthropic.claude-haiku-5-5', '' for an id without a geo prefix."""
    return _strip_geo((model_id or "").strip())[0]


def is_claude_model(model_id: str | None) -> bool:
    _, rest = _strip_geo((model_id or "").strip().lower())
    return rest.startswith(("claude-", "anthropic.claude-"))


def to_anthropic_model_id(model_id: str) -> str:
    """The Anthropic API id for `model_id` in either dialect; UnsupportedModelError for a
    model the Anthropic API does not serve."""
    raw = (model_id or "").strip()
    _, rest = _strip_geo(raw)
    if rest.startswith("anthropic."):
        rest = _BEDROCK_VERSION_SUFFIX.sub("", rest[len("anthropic.") :])
    if not rest.startswith("claude-"):
        raise UnsupportedModelError(
            f"model {raw!r} is not a Claude model and cannot run on the Anthropic API "
            "(SOVA_LLM_PROVIDER=anthropic). Clear the override with `sova agents set-model "
            "<agent_key> default`, set a claude-* id, or switch back with "
            "SOVA_LLM_PROVIDER=bedrock."
        )
    return rest


def to_bedrock_model_id(model_id: str, like: str | None = None) -> str:
    """The Bedrock Converse id for a bare first-party Claude id, with the geo prefix of
    `like` (the configured Bedrock chat model); any other id is returned unchanged."""
    raw = (model_id or "").strip()
    if not raw.startswith("claude-"):
        return raw
    return f"{geo_prefix(like)}anthropic.{BEDROCK_DATED_IDS.get(raw, raw)}"
