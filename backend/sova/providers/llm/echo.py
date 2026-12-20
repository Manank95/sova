import hashlib
import json
import re
import time
from collections.abc import Iterator
from typing import Any

from sova.providers.base import (
    ChatEvent,
    Heartbeat,
    LLMProvider,
    LLMResponse,
    StopEvent,
    TextDelta,
    ToolCall,
    ToolCallEvent,
    ToolChatProvider,
    ToolSpec,
    UsageEvent,
)


class EchoLLM(LLMProvider, ToolChatProvider):
    """Deterministic fake for tests and model-free development. Echoes the last
    user message; embeds via seeded hashing so vectors are stable across runs.

    `stream_chat` plays a SCRIPT, one step per model call, so a tool loop can be tested
    with no model: each step is `{"text": str, "tools": [{"name", "arguments"}],
    "stop": str, "usage": {...}, "raise": Exception}` (every key optional). A step with
    tools stops with `tool_use`; the last step, or an exhausted script, ends the turn.
    For the paths a real provider has: `"partial_usage": {...}` sends an early, partial
    usage reading before the text; `"raise_after_text": Exception` fails after the text
    was streamed; `"backup": True` marks the usage as answered by a backup provider;
    `"sleep": seconds` waits before each piece of text (a slow stream);
    `"silent": n` sends n `Heartbeat`s first, each after `sleep` seconds (a model that
    thinks or writes a tool input: nothing a reader sees).
    A step may also be a callable taking the message list and returning such a dict, for
    a scripted model that reacts to what it was shown. `stream_calls` records what each
    call received."""

    name = "echo"
    call_timeout = True

    def __init__(
        self,
        embedding_dim: int = 1024,
        script: list[Any] | None = None,
        replies: list[Any] | None = None,
    ):
        self._dim = embedding_dim
        self._script = list(script or [])
        # Queued answers for plain `chat()` calls (a str, or a dict sent as JSON), for a
        # test whose turn also makes a no-tools call; without any, `chat()` echoes.
        self._replies = list(replies or [])
        self.stream_calls: list[dict[str, Any]] = []
        self.chat_calls: list[list[dict[str, Any]]] = []
        self.chat_timeouts: list[float | None] = []

    def chat(
        self,
        messages: list[dict[str, str]],
        model: str | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,  # no generation here: accepted and ignored
        timeout_s: float | None = None,
    ) -> LLMResponse:
        self.chat_calls.append(list(messages))
        self.chat_timeouts.append(timeout_s)
        if self._replies:
            reply = self._replies.pop(0)
            text = reply if isinstance(reply, str) else json.dumps(reply)
            return LLMResponse(text=text, model=model or "echo", tokens_in=50, tokens_out=30)
        last_user = next((m["content"] for m in reversed(messages) if m.get("role") == "user"), "")
        return LLMResponse(text=f"ECHO: {last_user}", model="echo")

    def stream_chat(
        self,
        messages: list[dict[str, Any]],
        tools: list[ToolSpec],
        model: str | None = None,
        max_tokens: int | None = None,
        timeout_s: float | None = None,
    ) -> Iterator[ChatEvent]:
        self.stream_calls.append(
            {
                "messages": list(messages),
                "tools": [t.name for t in tools],
                "model": model,
                "max_tokens": max_tokens,
                "timeout_s": timeout_s,
            }
        )
        n = len(self.stream_calls)
        if self._script:
            step = self._script.pop(0)
            if callable(step):
                step = step(messages)
        else:
            last_user = next(
                (m.get("content") for m in reversed(messages) if m.get("role") == "user"), ""
            )
            step = {"text": f"ECHO: {last_user}"}
        if step.get("raise") is not None:
            raise step["raise"]
        used = model or "echo"
        if step.get("partial_usage") is not None:
            early = {"input": 0, "output": 0, "cache_read": 0, "cache_write": 0}
            early.update(step["partial_usage"])
            yield UsageEvent(
                model=step.get("model") or used,
                tokens_in=early["input"],
                tokens_out=early["output"],
                cache_read_tokens=early["cache_read"],
                cache_write_tokens=early["cache_write"],
                provider=self.name,
                partial=True,
            )
        for _ in range(int(step.get("silent") or 0)):
            if step.get("sleep"):
                time.sleep(float(step["sleep"]))
            yield Heartbeat()
        text = step.get("text") or ""
        for chunk in re.findall(r"\s*\S+\s*", text):  # several deltas, like a real stream
            if step.get("sleep"):
                time.sleep(float(step["sleep"]))
            yield TextDelta(chunk)
        if step.get("raise_after_text") is not None:
            raise step["raise_after_text"]
        calls = [
            ToolCall(
                id=t.get("id") or f"echo-{n}-{i}",
                name=t["name"],
                arguments=t.get("arguments") if "invalid" not in t else None,
                raw=str(t.get("arguments")),
                invalid=t.get("invalid"),
            )
            for i, t in enumerate(step.get("tools") or [])
        ]
        for call in calls:
            yield ToolCallEvent(call)
        usage = {"input": 100, "output": 20, "cache_read": 0, "cache_write": 0}
        usage.update(step.get("usage") or {})
        yield UsageEvent(
            model=step.get("model") or model or "echo",
            tokens_in=usage["input"],
            tokens_out=usage["output"],
            cache_read_tokens=usage["cache_read"],
            cache_write_tokens=usage["cache_write"],
            provider=self.name,
            raw={"backup_for": "anthropic", "provider": "bedrock"} if step.get("backup") else {},
        )
        yield StopEvent(
            reason=step.get("stop") or ("tool_use" if calls else "end_turn"),
            message={
                "role": "assistant",
                "content": text,
                "provider": self.name,
                "tool_calls": [
                    {"id": c.id, "name": c.name, "arguments": c.arguments or {}} for c in calls
                ],
                "native": None,
            },
            detail=step.get("detail"),
        )

    def embed(self, texts: list[str]) -> list[list[float]]:
        vectors = []
        for text in texts:
            vec: list[float] = []
            counter = 0
            while len(vec) < self._dim:
                digest = hashlib.sha256(f"{text}:{counter}".encode()).digest()
                vec.extend(b / 255.0 for b in digest)
                counter += 1
            vectors.append(vec[: self._dim])
        return vectors
