"""Which model provider answers a chat turn, resolved per request.

Today there is one answer: Sova's own configured provider (`get_llm_provider`), whose
key lives in the environment and is read by the provider factory. Chat code never sees a
key, so none can reach a log line, a response or a stored message.

Bring-your-own-key (a plan's `chat.byo_key`) is the reason this is an interface:
`set_key_resolver` installs one that returns a provider built on the user's key, fetched
from wherever P6 stores it. A resolver must return the provider and say whose key it is
(`source`), and must never return, log or store the key itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from sova.api.v1.access import Principal
from sova.config import Settings
from sova.providers.base import ToolChatProvider, require_tool_chat


@dataclass
class ResolvedProvider:
    provider: ToolChatProvider  # the streamed, tool-using side
    llm: Any  # the same object as an LLMProvider (the no-tools reader calls `chat`)
    source: Literal["sova", "user"] = "sova"


class KeyResolver(Protocol):
    def resolve(self, p: Principal, settings: Settings) -> ResolvedProvider: ...


class SovaKeyResolver:
    def resolve(self, p: Principal, settings: Settings) -> ResolvedProvider:
        from sova.providers.llm import get_llm_provider

        llm = get_llm_provider(settings)
        return ResolvedProvider(provider=require_tool_chat(llm), llm=llm, source="sova")


_resolver: KeyResolver = SovaKeyResolver()


def set_key_resolver(resolver: KeyResolver | None) -> None:
    global _resolver
    _resolver = resolver or SovaKeyResolver()


def provider_for(p: Principal, settings: Settings) -> ResolvedProvider:
    return _resolver.resolve(p, settings)


def byo_key_allowed(p: Principal) -> bool:
    return bool(p.capability("chat").limits.get("byo_key"))
