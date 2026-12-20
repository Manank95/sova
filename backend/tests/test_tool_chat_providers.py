"""The tools-and-streaming capability of the chat providers (`ToolChatProvider`, P5 M3).

No network. The Anthropic adapter is driven through the real `anthropic` SDK over an
httpx2 MockTransport that plays a recorded-shape server-sent-event stream, so the request
the installed SDK serializes and the stream it parses are the real ones. The Bedrock
adapter is driven by a fake `converse_stream` client that plays the event dictionaries
of the installed botocore model."""

from __future__ import annotations

import json

import anthropic
import httpx2
import pytest

from sova.providers.base import (
    LLMProvider,
    LLMResponse,
    StopEvent,
    TextDelta,
    ToolCallEvent,
    ToolChatProvider,
    ToolChatUnsupported,
    ToolSpec,
    UsageEvent,
    require_tool_chat,
)
from sova.providers.llm import anthropic_api
from sova.providers.llm.anthropic_api import AnthropicLLM
from sova.providers.llm.bedrock import BedrockLLM
from sova.providers.llm.echo import EchoLLM
from sova.providers.llm.ollama import OllamaLLM

SECRET = "sk-ant-test-DO-NOT-LEAK-0123456789"
TOOLS = [
    ToolSpec(
        "book_summary",
        "The paper book now.",
        {"type": "object", "properties": {}, "additionalProperties": False},
    ),
    ToolSpec(
        "events",
        "The news stream.",
        {"type": "object", "properties": {"limit": {"type": "integer"}}},
    ),
]
MESSAGES = [
    {"role": "system", "content": "You are Sova chat.", "cache": True},
    {"role": "system", "content": "viewer: owner"},
    {"role": "user", "content": "earlier question"},
    {"role": "assistant", "content": "earlier answer"},
    {"role": "user", "content": "How is the book?"},
]


@pytest.fixture(autouse=True)
def _fresh_outage_state():
    anthropic_api.reset_outage_state()
    yield
    anthropic_api.reset_outage_state()


# -------------------------------------------------------------- Anthropic, on the wire
def _sse(*events: dict) -> bytes:
    return "".join(f"event: {e['type']}\ndata: {json.dumps(e)}\n\n" for e in events).encode()


def _start(usage=None) -> dict:
    return {
        "type": "message_start",
        "message": {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-haiku-5-5",
            "content": [],
            "stop_reason": None,
            "stop_sequence": None,
            "usage": usage
            or {
                "input_tokens": 30,
                "output_tokens": 1,
                "cache_read_input_tokens": 4000,
                "cache_creation_input_tokens": 200,
            },
        },
    }


def _block(index: int, start: dict, *deltas: dict) -> list[dict]:
    out = [{"type": "content_block_start", "index": index, "content_block": start}]
    out += [{"type": "content_block_delta", "index": index, "delta": d} for d in deltas]
    out.append({"type": "content_block_stop", "index": index})
    return out


def _end(stop_reason: str, output_tokens: int = 42, **delta) -> list[dict]:
    return [
        {
            "type": "message_delta",
            "delta": {"stop_reason": stop_reason, "stop_sequence": None, **delta},
            "usage": {"output_tokens": output_tokens},
        },
        {"type": "message_stop"},
    ]


TOOL_TURN = _sse(
    _start(),
    *_block(
        0,
        {"type": "thinking", "thinking": "", "signature": ""},
        {"type": "signature_delta", "signature": "sig-abc"},
    ),
    *_block(
        1,
        {"type": "text", "text": ""},
        {"type": "text_delta", "text": "Let me "},
        {"type": "text_delta", "text": "check."},
    ),
    *_block(
        2,
        {"type": "tool_use", "id": "toolu_1", "name": "book_summary", "input": {}},
        {"type": "input_json_delta", "partial_json": ""},
    ),
    *_block(
        3,
        {"type": "tool_use", "id": "toolu_2", "name": "events", "input": {}},
        {"type": "input_json_delta", "partial_json": '{"lim'},
        {"type": "input_json_delta", "partial_json": 'it": 3}'},
    ),
    *_end("tool_use"),
)
ANSWER_TURN = _sse(
    _start({"input_tokens": 900, "output_tokens": 1, "cache_read_input_tokens": 4200}),
    *_block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": "Equity is up [1]."}),
    *_end("end_turn", 12),
)


def _client(*bodies, seen: list | None = None):
    queue = list(bodies)

    def handler(request: httpx2.Request) -> httpx2.Response:
        if seen is not None:
            seen.append(json.loads(request.content))
        item = queue.pop(0)
        if isinstance(item, httpx2.Response):
            return item
        return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=item)

    return anthropic.Anthropic(
        api_key=SECRET,
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )


class StreamingBackup(LLMProvider, ToolChatProvider):
    """Stands in for the Bedrock chat path as the Anthropic provider's backup."""

    name = "bedrock"

    def __init__(self):
        self.calls: list[dict] = []

    def chat(self, messages, model=None, temperature=None, max_tokens=None):
        return LLMResponse(text="from bedrock", model=model or "x")

    def embed(self, texts):
        return [[0.0] for _ in texts]

    def stream_chat(self, messages, tools, model=None, max_tokens=None):
        self.calls.append({"model": model, "max_tokens": max_tokens, "tools": len(tools)})
        yield TextDelta("from the backup")
        yield UsageEvent(model=model, tokens_in=5, tokens_out=3, provider=self.name)
        yield StopEvent("end_turn", {"role": "assistant", "content": "from the backup"})


def test_anthropic_streams_text_tool_calls_usage_and_stop_through_the_real_sdk():
    seen: list = []
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(TOOL_TURN, ANSWER_TURN, seen=seen))
    events = list(llm.stream_chat(MESSAGES, TOOLS, max_tokens=1200))

    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Let me ", "check."]
    calls = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert [(c.id, c.name, c.arguments) for c in calls] == [
        ("toolu_1", "book_summary", {}),
        ("toolu_2", "events", {"limit": 3}),
    ]
    usages = [e for e in events if isinstance(e, UsageEvent)]
    assert usages[0].partial and usages[0].tokens_in == 30  # the early reading, input side
    final = usages[-1]
    assert not final.partial and final.model == "claude-haiku-5-5" and final.provider == "anthropic"
    assert (final.tokens_in, final.tokens_out) == (30, 42)
    assert (final.cache_read_tokens, final.cache_write_tokens) == (4000, 200)
    stop = events[-1]
    assert isinstance(stop, StopEvent) and stop.reason == "tool_use"
    assert stop.message["content"] == "Let me check."
    assert [c["id"] for c in stop.message["tool_calls"]] == ["toolu_1", "toolu_2"]

    body = seen[0]
    assert body["stream"] is True and body["model"] == "claude-haiku-5-5"
    assert body["max_tokens"] == 2584  # 1200 x 1.3 for the tokenizer + 1024 headroom
    assert body["output_config"] == {"effort": "low"}
    assert [t["name"] for t in body["tools"]] == ["book_summary", "events"]
    assert all(set(t) == {"name", "description", "input_schema"} for t in body["tools"])
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert "cache_control" not in body["system"][1]
    assert [m["role"] for m in body["messages"]] == ["user", "assistant", "user"]
    # Nothing the current models reject, and no forced tool use.
    assert not {"temperature", "top_p", "top_k", "thinking", "tool_choice"} & set(body)

    # The second call of the loop: the assistant step goes back AS RETURNED (the thinking
    # block and its signature included), followed by both results in one user message.
    results = {
        "role": "tool",
        "results": [
            {"id": "toolu_1", "name": "book_summary", "content": "equity 100"},
            {"id": "toolu_2", "name": "events", "content": "boom", "is_error": True},
        ],
    }
    second = list(llm.stream_chat([*MESSAGES, stop.message, results], TOOLS, max_tokens=1200))
    assert isinstance(second[-1], StopEvent) and second[-1].reason == "end_turn"
    assert not [e for e in second if isinstance(e, ToolCallEvent)]
    sent = seen[1]["messages"]
    assert [m["role"] for m in sent] == ["user", "assistant", "user", "assistant", "user"]
    assert [b["type"] for b in sent[3]["content"]] == ["thinking", "text", "tool_use", "tool_use"]
    assert sent[3]["content"][0]["signature"] == "sig-abc"
    assert sent[3]["content"][3]["input"] == {"limit": 3}
    assert sent[4]["content"] == [
        {"type": "tool_result", "tool_use_id": "toolu_1", "content": "equity 100"},
        {"type": "tool_result", "tool_use_id": "toolu_2", "content": "boom", "is_error": True},
    ]
    assert SECRET not in repr(llm) + json.dumps(seen)


def test_anthropic_never_hands_on_tool_calls_of_a_truncated_or_refused_reply():
    cut = _sse(
        _start(),
        *_block(
            0,
            {"type": "tool_use", "id": "toolu_9", "name": "events", "input": {}},
            {"type": "input_json_delta", "partial_json": '{"limit": 3'},
        ),
        *_end("max_tokens"),
    )
    refused = _sse(
        _start(),
        *_block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": "I can"}),
        *_end(
            "refusal",
            stop_details={"type": "refusal", "category": "cyber", "explanation": "declined"},
        ),
    )
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(cut, refused))
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert not [e for e in events if isinstance(e, ToolCallEvent)]
    assert events[-1].reason == "max_tokens" and "tool_calls" not in events[-1].message

    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert events[-1].reason == "refusal" and events[-1].detail == "declined"
    assert [e for e in events if isinstance(e, UsageEvent) and not e.partial]  # still billed


def test_anthropic_outage_before_any_text_is_answered_by_the_backup_and_remembered():
    backup = StreamingBackup()
    down = httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error"}})
    llm = AnthropicLLM(
        "claude-haiku-5-5",
        client=_client(down),
        backup=backup,
        backup_model="us.anthropic.claude-haiku-5-5",
        clock=lambda: 100.0,
    )
    events = list(llm.stream_chat(MESSAGES, TOOLS, max_tokens=500))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["from the backup"]
    usage = next(e for e in events if isinstance(e, UsageEvent))
    assert usage.raw["backup_for"] == "anthropic" and usage.raw["backup_kind"] == "auth"
    assert backup.calls == [
        {"model": "us.anthropic.claude-haiku-5-5", "max_tokens": 500, "tools": 2}
    ]
    # Inside the cooldown the next call goes straight to the backup: no request is made
    # (the mock transport has nothing left to answer with).
    assert llm.backup_active()
    list(llm.stream_chat(MESSAGES, TOOLS))
    assert len(backup.calls) == 2


def test_anthropic_caller_errors_and_missing_tool_backup_are_not_masked():
    bad = httpx2.Response(400, json={"type": "error", "error": {"type": "invalid_request_error"}})
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(bad), backup=StreamingBackup())
    with pytest.raises(anthropic.BadRequestError):
        list(llm.stream_chat(MESSAGES, TOOLS))
    assert not llm.backup_active()  # a 400 is the caller's problem, not an outage

    class ChatOnly(LLMProvider):
        name = "bedrock"

        def chat(self, messages, model=None, temperature=None, max_tokens=None):
            return LLMResponse(text="x", model="x")

        def embed(self, texts):
            return []

    down = httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error"}})
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(down), backup=ChatOnly())
    with pytest.raises(ToolChatUnsupported, match="backup provider cannot run chat tools"):
        list(llm.stream_chat(MESSAGES, TOOLS))


def test_anthropic_rebuilds_an_assistant_step_another_provider_wrote():
    seen: list = []
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(ANSWER_TURN, seen=seen))
    step = {
        "role": "assistant",
        "content": "Checking.",
        "provider": "bedrock",
        "native": [{"text": "Checking."}, {"toolUse": {"toolUseId": "tu_1", "name": "events"}}],
        "tool_calls": [{"id": "tu_1", "name": "events", "arguments": {"limit": 2}}],
    }
    results = {"role": "tool", "results": [{"id": "tu_1", "name": "events", "content": "rows"}]}
    list(llm.stream_chat([*MESSAGES, step, results], TOOLS))
    rebuilt = seen[0]["messages"][-2]["content"]
    assert rebuilt == [
        {"type": "text", "text": "Checking."},
        {"type": "tool_use", "id": "tu_1", "name": "events", "input": {"limit": 2}},
    ]


# ----------------------------------------------------------------------- Bedrock
class FakeStreamClient:
    def __init__(self, *streams, fail_first=None):
        self.streams = list(streams)
        self.calls: list[dict] = []
        self.fail_first = fail_first

    def converse_stream(self, **kwargs):
        self.calls.append(kwargs)
        if self.fail_first is not None and len(self.calls) == 1:
            raise self.fail_first
        return {"stream": iter(self.streams.pop(0))}


BEDROCK_TOOL_TURN = [
    {"messageStart": {"role": "assistant"}},
    {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"reasoningContent": {"text": "hm"}}}},
    {
        "contentBlockDelta": {
            "contentBlockIndex": 0,
            "delta": {"reasoningContent": {"signature": "sig-bedrock"}},
        }
    },
    {"contentBlockStop": {"contentBlockIndex": 0}},
    {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": "Looking "}}},
    {"contentBlockDelta": {"contentBlockIndex": 1, "delta": {"text": "now."}}},
    {"contentBlockStop": {"contentBlockIndex": 1}},
    {
        "contentBlockStart": {
            "contentBlockIndex": 2,
            "start": {"toolUse": {"toolUseId": "tooluse_1", "name": "events"}},
        }
    },
    {"contentBlockDelta": {"contentBlockIndex": 2, "delta": {"toolUse": {"input": '{"limit"'}}}},
    {"contentBlockDelta": {"contentBlockIndex": 2, "delta": {"toolUse": {"input": ": 4}"}}}},
    {"contentBlockStop": {"contentBlockIndex": 2}},
    {"messageStop": {"stopReason": "tool_use"}},
    {
        "metadata": {
            "usage": {
                "inputTokens": 120,
                "outputTokens": 33,
                "totalTokens": 153,
                "cacheReadInputTokens": 3000,
                "cacheWriteInputTokens": 0,
            }
        }
    },
]
BEDROCK_ANSWER = [
    {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "Done."}}},
    {"messageStop": {"stopReason": "end_turn"}},
    {"metadata": {"usage": {"inputTokens": 200, "outputTokens": 4}}},
]
MODEL = "us.anthropic.claude-haiku-5-5"


def test_bedrock_streams_text_tool_calls_usage_and_passes_reasoning_back():
    client = FakeStreamClient(BEDROCK_TOOL_TURN, BEDROCK_ANSWER)
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=client)
    events = list(llm.stream_chat(MESSAGES, TOOLS, max_tokens=800))

    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Looking ", "now."]
    (call,) = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert (call.id, call.name, call.arguments) == ("tooluse_1", "events", {"limit": 4})
    usage = next(e for e in events if isinstance(e, UsageEvent))
    assert (usage.model, usage.tokens_in, usage.tokens_out, usage.cache_read_tokens) == (
        MODEL,
        120,
        33,
        3000,
    )
    stop = events[-1]
    assert stop.reason == "tool_use" and stop.message["provider"] == "bedrock"

    sent = client.calls[0]
    assert sent["modelId"] == MODEL and sent["inferenceConfig"] == {"maxTokens": 800}
    assert [t["toolSpec"]["name"] for t in sent["toolConfig"]["tools"]] == [
        "book_summary",
        "events",
    ]
    assert sent["toolConfig"]["tools"][1]["toolSpec"]["inputSchema"] == {
        "json": TOOLS[1].input_schema
    }
    assert sent["system"] == [
        {"text": "You are Sova chat."},
        {"cachePoint": {"type": "default"}},
        {"text": "viewer: owner"},
    ]
    assert "toolChoice" not in sent["toolConfig"]

    results = {
        "role": "tool",
        "results": [{"id": "tooluse_1", "name": "events", "content": "boom", "is_error": True}],
    }
    second = list(llm.stream_chat([*MESSAGES, stop.message, results], TOOLS))
    assert second[-1].reason == "end_turn"
    turns = client.calls[1]["messages"]
    assert turns[-2]["content"] == [
        {"reasoningContent": {"reasoningText": {"text": "hm", "signature": "sig-bedrock"}}},
        {"text": "Looking now."},
        {"toolUse": {"toolUseId": "tooluse_1", "name": "events", "input": {"limit": 4}}},
    ]
    assert turns[-1] == {
        "role": "user",
        "content": [
            {
                "toolResult": {
                    "toolUseId": "tooluse_1",
                    "content": [{"text": "boom"}],
                    "status": "error",
                }
            }
        ],
    }


def test_bedrock_reports_unparsable_tool_input_and_keeps_the_entitlement_fallback():
    broken = [
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {"toolUse": {"toolUseId": "tooluse_2", "name": "events"}},
            }
        },
        {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"toolUse": {"input": '{"lim'}}}},
        {"messageStop": {"stopReason": "tool_use"}},
        {"metadata": {"usage": {"inputTokens": 10, "outputTokens": 2}}},
    ]

    class Denied(Exception):
        response = {
            "Error": {
                "Code": "AccessDeniedException",
                "Message": "anthropic.claude-haiku-5-5 is not available for this account. "
                "Contact AWS Sales.",
            }
        }

    client = FakeStreamClient(broken, fail_first=Denied())
    fallback = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=client, fallback_model=fallback)
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert [c["modelId"] for c in client.calls] == [MODEL, fallback]
    (call,) = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert call.arguments is None and "not valid JSON" in call.invalid and call.raw == '{"lim'
    usage = next(e for e in events if isinstance(e, UsageEvent))
    assert usage.model == fallback and usage.raw["fallback_from"] == MODEL  # the model billed
    assert llm.effective_model() == fallback  # remembered for the cooldown


def test_bedrock_cut_off_or_blocked_replies_carry_no_tool_calls():
    cut = [
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {"toolUse": {"toolUseId": "t", "name": "events"}},
            }
        },
        {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"toolUse": {"input": "{}"}}}},
        {"messageStop": {"stopReason": "max_tokens"}},
        {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 1}}},
    ]
    blocked = [
        {"messageStop": {"stopReason": "content_filtered"}},
        {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 0}}},
    ]
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=FakeStreamClient(cut, blocked))
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert events[-1].reason == "max_tokens" and not any(
        isinstance(e, ToolCallEvent) for e in events
    )
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert events[-1].reason == "refusal" and events[-1].detail == "content_filtered"


# -------------------------------------------------------------- echo and ollama
def test_echo_plays_a_script_and_ollama_says_it_cannot_run_tools():
    seen = []
    echo = EchoLLM(
        script=[
            {"text": "one two", "tools": [{"name": "events", "arguments": {"limit": 1}}]},
            lambda messages: seen.append(len(messages)) or {"text": "after the tool"},
        ],
        replies=[{"answered": True}],
    )
    first = list(echo.stream_chat(MESSAGES, TOOLS, model="m"))
    assert [e.text for e in first if isinstance(e, TextDelta)] == ["one ", "two"]
    assert first[-1].reason == "tool_use" and first[-1].message["tool_calls"][0]["name"] == "events"
    second = list(echo.stream_chat([*MESSAGES, first[-1].message], TOOLS))
    assert second[-1].reason == "end_turn" and seen == [6]
    third = list(echo.stream_chat(MESSAGES, TOOLS))  # script exhausted: it echoes
    assert "".join(e.text for e in third if isinstance(e, TextDelta)) == "ECHO: How is the book?"
    assert [c["tools"] for c in echo.stream_calls][0] == ["book_summary", "events"]
    assert json.loads(echo.chat(MESSAGES).text) == {"answered": True}
    assert echo.chat(MESSAGES).text.startswith("ECHO: ")  # existing behaviour, unchanged
    assert require_tool_chat(echo) is echo

    ollama = OllamaLLM("http://127.0.0.1:9", "llama3", "mxbai-embed-large")
    assert not isinstance(ollama, ToolChatProvider)
    with pytest.raises(ToolChatUnsupported, match="'ollama' provider cannot run chat tools"):
        require_tool_chat(ollama)


# ------------------------------------------------- review round (M1, S8): stop reasons
TOOL_BLOCK = {"type": "tool_use", "id": "toolu_t", "name": "events", "input": {}}


def _tool_reply(stop, *partials, text=None):
    blocks = []
    index = 0
    if text is not None:
        blocks += _block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": text})
        index = 1
    blocks += _block(
        index, TOOL_BLOCK, *({"type": "input_json_delta", "partial_json": p} for p in partials)
    )
    end = (
        _end(stop)
        if stop is not None
        else [
            {
                "type": "message_delta",
                "delta": {"stop_reason": None, "stop_sequence": None},
                "usage": {"output_tokens": 3},
            },
            {"type": "message_stop"},
        ]
    )
    return _sse(_start(), *blocks, *end)


@pytest.mark.parametrize(
    "stop", ["max_tokens", "refusal", "model_context_window_exceeded", "pause_turn", "end_turn"]
)
def test_anthropic_hands_on_tool_calls_only_when_the_reply_stopped_with_tool_use(stop):
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(_tool_reply(stop, '{"limit": 3}')))
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert not [e for e in events if isinstance(e, ToolCallEvent)]
    assert events[-1].reason == stop and "tool_calls" not in events[-1].message
    assert "native" not in events[-1].message
    assert [e for e in events if isinstance(e, UsageEvent) and not e.partial]  # still metered


def test_anthropic_a_missing_stop_reason_is_an_error_not_an_end_turn():
    from sova.providers.base import ChatStreamError

    llm = AnthropicLLM("claude-haiku-5-5", client=_client(_tool_reply(None, '{"limit": 3}')))
    events = []
    with pytest.raises(ChatStreamError, match="without a stop reason"):
        for event in llm.stream_chat(MESSAGES, TOOLS):
            events.append(event)
    assert not [e for e in events if isinstance(e, ToolCallEvent)]


@pytest.mark.parametrize(
    "partials, problem",
    [
        (['{"limit": 3, "query": "abc'], "not valid JSON"),  # the SDK snapshot: {"limit": 3}
        (['{"limit": 3]'], "not valid JSON"),
        (["[1, 2]"], "not a JSON object"),
        (['{"limit": 3}', " trailing"], "not valid JSON"),
    ],
)
def test_anthropic_tool_input_is_the_streamed_text_parsed_strictly(partials, problem):
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(_tool_reply("tool_use", *partials)))
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    (call,) = [e.call for e in events if isinstance(e, ToolCallEvent)]
    assert call.arguments is None and problem in call.invalid and call.raw == "".join(partials)
    # What goes back to the API is an object, never the broken text.
    assert events[-1].message["native"][-1]["input"] == {}
    ok = AnthropicLLM(
        "claude-haiku-5-5", client=_client(_tool_reply("tool_use", '{"limit"', ": 3}"))
    )
    (good,) = [e.call for e in ok.stream_chat(MESSAGES, TOOLS) if isinstance(e, ToolCallEvent)]
    assert good.arguments == {"limit": 3} and good.invalid is None
    none = AnthropicLLM("claude-haiku-5-5", client=_client(_tool_reply("tool_use")))
    (empty,) = [e.call for e in none.stream_chat(MESSAGES, TOOLS) if isinstance(e, ToolCallEvent)]
    assert empty.arguments == {}  # no input at all: a tool with no arguments


def test_anthropic_never_sends_a_blank_text_block_back():
    reply = _sse(
        _start(),
        *_block(0, {"type": "text", "text": ""}, {"type": "text_delta", "text": "  "}),
        *_block(1, TOOL_BLOCK, {"type": "input_json_delta", "partial_json": "{}"}),
        *_end("tool_use"),
    )
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(reply))
    stop = list(llm.stream_chat(MESSAGES, TOOLS))[-1]
    assert [b["type"] for b in stop.message["native"]] == ["tool_use"]


class _Body(httpx2.SyncByteStream):
    def __init__(self, chunks, fail):
        self.chunks, self.fail = chunks, fail

    def __iter__(self):
        yield from self.chunks
        raise self.fail


OVERLOADED = (
    b'event: error\ndata: {"type": "error", "error": {"type": "overloaded_error", '
    b'"message": "Overloaded"}}\n\n'
)


@pytest.mark.parametrize("kind", ["overloaded event", "read error"])
def test_anthropic_a_stream_that_breaks_before_any_text_goes_to_the_backup(kind):
    def transport(request):
        if kind == "overloaded event":
            return httpx2.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse(_start()) + OVERLOADED,
            )
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_Body([_sse(_start())], httpx2.ReadError("connection reset")),
        )

    client = anthropic.Anthropic(
        api_key=SECRET,
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(transport)),
    )
    backup = StreamingBackup()
    llm = AnthropicLLM(
        "claude-haiku-5-5",
        client=client,
        backup=backup,
        backup_model="us.anthropic.claude-haiku-5-5",
        clock=lambda: 5.0,
    )
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["from the backup"]
    assert len(backup.calls) == 1 and llm.backup_active()


def test_anthropic_a_stream_that_breaks_after_text_raises_and_is_not_restarted():
    def transport(request):
        body = _sse(
            _start(),
            {
                "type": "content_block_start",
                "index": 0,
                "content_block": {"type": "text", "text": ""},
            },
            {
                "type": "content_block_delta",
                "index": 0,
                "delta": {"type": "text_delta", "text": "Half an"},
            },
        )
        return httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=body + OVERLOADED
        )

    client = anthropic.Anthropic(
        api_key=SECRET,
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(transport)),
    )
    backup = StreamingBackup()
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup, clock=lambda: 5.0)
    seen = []
    with pytest.raises(anthropic.APIStatusError):
        for event in llm.stream_chat(MESSAGES, TOOLS):
            seen.append(event)
    assert [e.text for e in seen if isinstance(e, TextDelta)] == ["Half an"] and not backup.calls
    assert llm.backup_active()  # remembered: the next call goes straight to the backup


@pytest.mark.parametrize(
    "stop, reason",
    [
        ("model_context_window_exceeded", "model_context_window_exceeded"),
        ("malformed_tool_use", "malformed_tool_use"),
        ("malformed_model_output", "malformed_model_output"),
        ("max_tokens", "max_tokens"),
        ("guardrail_intervened", "refusal"),
    ],
)
def test_bedrock_hands_on_tool_calls_only_on_tool_use(stop, reason):
    turn = [
        {
            "contentBlockStart": {
                "contentBlockIndex": 0,
                "start": {"toolUse": {"toolUseId": "t1", "name": "events"}},
            }
        },
        {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"toolUse": {"input": "{}"}}}},
        {"messageStop": {"stopReason": stop}},
        {"metadata": {"usage": {"inputTokens": 1, "outputTokens": 1}}},
    ]
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=FakeStreamClient(turn))
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert not [e for e in events if isinstance(e, ToolCallEvent)]
    assert events[-1].reason == reason and "tool_calls" not in events[-1].message


def test_bedrock_closes_its_event_stream_and_rejects_a_missing_stop_reason():
    from sova.providers.base import ChatStreamError

    class Events:
        def __init__(self, items):
            self.items, self.closed = list(items), False

        def __iter__(self):
            return iter(self.items)

        def close(self):
            self.closed = True

    class Client:
        def __init__(self, events):
            self.events = events

        def converse_stream(self, **kwargs):
            return {"stream": self.events}

    text = {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": "a b"}}}
    stop = {"messageStop": {"stopReason": "end_turn"}}
    abandoned = Events([text, text, stop])
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=Client(abandoned))
    stream = llm.stream_chat(MESSAGES, TOOLS)
    assert isinstance(next(stream), TextDelta)
    stream.close()  # the turn was cancelled mid-reply
    assert abandoned.closed
    finished = Events([text, stop])
    list(
        BedrockLLM(region="us-east-1", chat_model=MODEL, client=Client(finished)).stream_chat(
            MESSAGES, TOOLS
        )
    )
    assert finished.closed
    blank = Events(
        [
            {"contentBlockDelta": {"contentBlockIndex": 0, "delta": {"text": " "}}},
            {"messageStop": {"stopReason": "tool_use"}},
        ]
    )
    last = list(
        BedrockLLM(region="us-east-1", chat_model=MODEL, client=Client(blank)).stream_chat(
            MESSAGES, TOOLS
        )
    )[-1]
    assert last.message["native"] == []  # a blank text block is never sent back
    with pytest.raises(ChatStreamError):
        list(
            BedrockLLM(
                region="us-east-1", chat_model=MODEL, client=Client(Events([text]))
            ).stream_chat(MESSAGES, TOOLS)
        )


# ------------------------ second review of M3: heartbeats and the caller's deadline
def _kinds(events) -> list[str]:
    return [type(e).__name__ for e in events]


def test_anthropic_hands_on_a_heartbeat_for_everything_that_is_not_text():
    """A reply that is all thinking and tool input: without heartbeats the caller would
    see one usage event at its start and nothing until its end."""
    silent = _sse(
        _start(),
        *_block(
            0,
            {"type": "thinking", "thinking": "", "signature": ""},
            {"type": "thinking_delta", "thinking": "Let me think. "},
            {"type": "thinking_delta", "thinking": "The book first."},
            {"type": "signature_delta", "signature": "sig-abc"},
        ),
        *_block(
            1,
            {"type": "tool_use", "id": "toolu_1", "name": "events", "input": {}},
            {"type": "input_json_delta", "partial_json": '{"lim'},
            {"type": "input_json_delta", "partial_json": 'it": 3}'},
        ),
        *_end("tool_use"),
    )
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(silent))
    events = list(llm.stream_chat(MESSAGES, TOOLS, max_tokens=1200))
    # usage (early), then one heartbeat per block start and per non-text delta, and only
    # then the complete tool call, the final usage and the stop.
    assert _kinds(events) == [
        "UsageEvent",
        *["Heartbeat"] * 7,
        "ToolCallEvent",
        "UsageEvent",
        "StopEvent",
    ]
    assert events[-3].call.arguments == {"limit": 3}
    # Text is not doubled by a heartbeat; its block start is one.
    llm = AnthropicLLM("claude-haiku-5-5", client=_client(ANSWER_TURN))
    assert _kinds(llm.stream_chat(MESSAGES, TOOLS)) == [
        "UsageEvent",
        "Heartbeat",
        "TextDelta",
        "UsageEvent",
        "StopEvent",
    ]


def _counting_client(handler, *, max_retries=2):
    seen: list[httpx2.Request] = []

    def transport(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return handler(request, len(seen))

    client = anthropic.Anthropic(
        api_key=SECRET,
        max_retries=max_retries,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(transport)),
    )
    return client, seen


def test_anthropic_a_callers_deadline_is_the_timeout_and_one_attempt():
    ok = lambda: httpx2.Response(  # noqa: E731
        200, headers={"content-type": "text/event-stream"}, content=ANSWER_TURN
    )
    busy = lambda: httpx2.Response(  # noqa: E731
        529, json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}}
    )

    # Without a deadline the SDK retries an overloaded reply itself, as before.
    client, seen = _counting_client(lambda r, n: busy() if n == 1 else ok())
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=StreamingBackup())
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert len(seen) == 2 and [e.text for e in events if isinstance(e, TextDelta)]
    assert seen[0].extensions["timeout"]["read"] == 600  # the SDK client's own default here

    # With one: a single request under that timeout; the overloaded reply is an outage
    # and goes to the backup at once, which is given what is left of the deadline.
    class TimedBackup(StreamingBackup):
        call_timeout = True

        def stream_chat(self, messages, tools, model=None, max_tokens=None, timeout_s=None):
            self.timeouts = [*getattr(self, "timeouts", []), timeout_s]
            yield from super().stream_chat(messages, tools, model=model, max_tokens=max_tokens)

    anthropic_api.reset_outage_state()
    client, seen = _counting_client(lambda r, n: busy() if n == 1 else ok())
    backup = TimedBackup()
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup)
    events = list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=7.5))
    assert len(seen) == 1 and 7.0 < seen[0].extensions["timeout"]["read"] <= 7.5
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["from the backup"]
    assert len(backup.timeouts) == 1 and 0 < backup.timeouts[0] <= 7.5
    # A backup that predates the argument is still called without it.
    anthropic_api.reset_outage_state()
    client, seen = _counting_client(lambda r, n: busy())
    old = StreamingBackup()
    list(AnthropicLLM("claude-haiku-5-5", client=client, backup=old).stream_chat(MESSAGES, TOOLS))
    assert len(old.calls) == 1


@pytest.mark.parametrize("where", ["before the response", "while reading the stream"])
def test_anthropic_running_into_the_callers_deadline_is_not_an_outage(where):
    def handler(request, n):
        if where == "before the response":
            raise httpx2.ReadTimeout("timed out", request=request)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            stream=_Body([_sse(_start())], httpx2.ReadTimeout("timed out")),
        )

    client, seen = _counting_client(handler)
    backup = StreamingBackup()
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup)
    with pytest.raises((anthropic.APITimeoutError, httpx2.TimeoutException)):
        list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=2.0))
    # The caller's limit: one request, no backup, nothing remembered for other callers.
    assert len(seen) == 1 and not backup.calls and not llm.backup_active()

    # The same failure with no deadline given is an outage, as before: the backup answers.
    client, seen = _counting_client(handler, max_retries=0)
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup)
    events = list(llm.stream_chat(MESSAGES, TOOLS))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["from the backup"]
    assert llm.backup_active()


def test_anthropic_chat_takes_the_callers_deadline_too():
    def handler(request, n):
        raise httpx2.ReadTimeout("timed out", request=request)

    client, seen = _counting_client(handler)
    backup = StreamingBackup()
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup)
    assert llm.call_timeout
    with pytest.raises(anthropic.APITimeoutError):
        llm.chat([{"role": "user", "content": "hi"}], timeout_s=1.5)
    assert len(seen) == 1 and 1.0 < seen[0].extensions["timeout"]["read"] <= 1.5
    assert not llm.backup_active()


def test_bedrock_hands_on_heartbeats_and_makes_one_attempt_under_a_deadline(monkeypatch):
    client = FakeStreamClient(BEDROCK_TOOL_TURN)
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=client)
    events = list(llm.stream_chat(MESSAGES, TOOLS, max_tokens=800))
    # Two reasoning deltas, the tool block's start and its two input deltas.
    assert _kinds(events) == [
        "Heartbeat",
        "Heartbeat",
        "TextDelta",
        "TextDelta",
        "Heartbeat",
        "Heartbeat",
        "Heartbeat",
        "ToolCallEvent",
        "UsageEvent",
        "StopEvent",
    ]

    class Throttled(Exception):
        response = {"Error": {"Code": "ThrottlingException", "Message": "slow down"}}

    from sova.providers.llm import bedrock

    waits: list[float] = []
    monkeypatch.setattr(bedrock, "_sleep", waits.append)
    # No deadline: the transient error is retried (the fake fails its first call only).
    client = FakeStreamClient(BEDROCK_ANSWER, fail_first=Throttled())
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=client)
    assert [e.text for e in llm.stream_chat(MESSAGES, TOOLS) if isinstance(e, TextDelta)] == [
        "Done."
    ]
    assert len(client.calls) == 2 and waits == [1.0]
    # A caller's deadline: one attempt, the error is the caller's to handle.
    client = FakeStreamClient(BEDROCK_ANSWER, fail_first=Throttled())
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=client)
    with pytest.raises(Throttled):
        list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=5.0))
    assert len(client.calls) == 1 and waits == [1.0] and llm.call_timeout


def test_bedrock_builds_a_single_attempt_client_for_a_deadline():
    """With a real botocore client (never called here) a deadline gets its own client:
    botocore fixes the timeout and the retries when the client is built."""
    import boto3

    real = boto3.client(
        "bedrock-runtime",
        region_name="us-east-1",
        aws_access_key_id="x",
        aws_secret_access_key="x",
    )
    llm = BedrockLLM(region="us-east-1", chat_model=MODEL, client=real)
    assert llm._client_for(None) is real
    timed = llm._client_for(12.5)
    assert timed is not real and timed.meta.config.read_timeout == 12.5
    assert (
        timed.meta.config.retries["total_max_attempts"] == 1
        and timed.meta.region_name == "us-east-1"
    )


def test_echo_plays_a_silent_step_and_records_the_deadline():
    from sova.providers.base import Heartbeat

    echo = EchoLLM(script=[{"silent": 3, "tools": [{"name": "book_summary", "arguments": {}}]}])
    events = list(echo.stream_chat(MESSAGES, TOOLS, timeout_s=4.0))
    assert _kinds(events)[:3] == ["Heartbeat"] * 3 and isinstance(events[0], Heartbeat)
    assert echo.stream_calls[0]["timeout_s"] == 4.0
    echo.chat([{"role": "user", "content": "x"}], timeout_s=2.0)
    assert echo.chat_timeouts == [2.0]


# ------------------- one retry on the primary before a transient failure is an outage
def _busy(retry_after: str | None = None) -> httpx2.Response:
    headers = {"retry-after": retry_after} if retry_after is not None else {}
    return httpx2.Response(
        529,
        headers=headers,
        json={"type": "error", "error": {"type": "overloaded_error", "message": "x"}},
    )


def _answer() -> httpx2.Response:
    return httpx2.Response(200, headers={"content-type": "text/event-stream"}, content=ANSWER_TURN)


@pytest.mark.parametrize(
    "retry_after, waited", [(None, 1.5), ("3", 3.0), ("60", 5.0), ("soon", 1.5)]
)
def test_anthropic_one_overloaded_reply_under_a_deadline_is_retried_on_the_primary(
    retry_after, waited
):
    client, seen = _counting_client(lambda r, n: _busy(retry_after) if n == 1 else _answer())
    backup, waits = StreamingBackup(), []
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup, sleep=waits.append)
    events = list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=60.0))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Equity is up [1]."]
    assert events[-2].provider == "anthropic" and not events[-2].raw.get("backup_for")
    # Two requests, one short wait, no backup, and no outage remembered for anyone.
    assert len(seen) == 2 and waits == [waited]
    assert not backup.calls and not llm.backup_active()
    assert anthropic_api._OUTAGE["since"] is None
    # The retry's timeout is what is left of the deadline, never more than was given.
    assert 0 < seen[1].extensions["timeout"]["read"] <= seen[0].extensions["timeout"]["read"] <= 60


def test_anthropic_two_overloaded_replies_in_a_row_go_to_the_backup():
    client, seen = _counting_client(lambda r, n: _busy())
    backup, waits = StreamingBackup(), []
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup, sleep=waits.append)
    events = list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=60.0))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["from the backup"]
    assert len(seen) == 2 and waits == [1.5] and len(backup.calls) == 1
    assert llm.backup_active()  # now it is an outage


def test_anthropic_no_retry_with_little_time_left_after_text_or_for_a_rejected_key():
    # Under 20 s of the deadline left: straight to the backup, as an outage.
    client, seen = _counting_client(lambda r, n: _busy() if n == 1 else _answer())
    backup, waits = StreamingBackup(), []
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup, sleep=waits.append)
    events = list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=19.0))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["from the backup"]
    assert len(seen) == 1 and not waits and llm.backup_active()

    # Text has reached the reader: the reply is not started over, here or anywhere.
    anthropic_api.reset_outage_state()
    half = _sse(
        _start(),
        {"type": "content_block_start", "index": 0, "content_block": {"type": "text", "text": ""}},
        {
            "type": "content_block_delta",
            "index": 0,
            "delta": {"type": "text_delta", "text": "Half"},
        },
    )
    client, seen = _counting_client(
        lambda r, n: httpx2.Response(
            200, headers={"content-type": "text/event-stream"}, content=half + OVERLOADED
        )
    )
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup, sleep=waits.append)
    with pytest.raises(anthropic.APIStatusError):
        list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=60.0))
    assert len(seen) == 1 and not waits

    # A rejected key does not heal in a second: no retry.
    anthropic_api.reset_outage_state()
    denied = httpx2.Response(401, json={"type": "error", "error": {"type": "authentication_error"}})
    client, seen = _counting_client(lambda r, n: denied)
    llm = AnthropicLLM(
        "claude-haiku-5-5", client=client, backup=StreamingBackup(), sleep=waits.append
    )
    list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=60.0))
    assert len(seen) == 1 and not waits and llm.backup_active()


def test_anthropic_a_stream_that_breaks_before_text_is_retried_once_under_a_deadline():
    def handler(request, n):
        if n == 1:
            return httpx2.Response(
                200,
                headers={"content-type": "text/event-stream"},
                content=_sse(_start()) + OVERLOADED,
            )
        return _answer()

    client, seen = _counting_client(handler)
    backup, waits = StreamingBackup(), []
    llm = AnthropicLLM("claude-haiku-5-5", client=client, backup=backup, sleep=waits.append)
    events = list(llm.stream_chat(MESSAGES, TOOLS, timeout_s=60.0))
    assert [e.text for e in events if isinstance(e, TextDelta)] == ["Equity is up [1]."]
    assert len(seen) == 2 and waits == [1.5] and not backup.calls and not llm.backup_active()
    # The final usage is the second attempt's alone (900 in, 12 out), not a sum.
    final = [e for e in events if isinstance(e, UsageEvent) and not e.partial][-1]
    assert (final.tokens_in, final.tokens_out) == (900, 12)


def test_anthropic_the_reader_call_gets_the_same_single_retry():
    reply = {
        "id": "msg_1",
        "type": "message",
        "role": "assistant",
        "model": "claude-haiku-5-5",
        "content": [{"type": "text", "text": "ok"}],
        "stop_reason": "end_turn",
        "stop_sequence": None,
        "usage": {"input_tokens": 5, "output_tokens": 1},
    }
    client, seen = _counting_client(
        lambda r, n: _busy() if n == 1 else httpx2.Response(200, json=reply)
    )
    waits: list[float] = []
    llm = AnthropicLLM(
        "claude-haiku-5-5", client=client, backup=StreamingBackup(), sleep=waits.append
    )
    out = llm.chat([{"role": "user", "content": "hi"}], timeout_s=60.0)
    assert out.text == "ok" and out.raw["provider"] == "anthropic"
    assert len(seen) == 2 and waits == [1.5] and not llm.backup_active()
    # Two in a row: the backup answers. With no deadline nothing here retries (the SDK does).
    client, seen = _counting_client(lambda r, n: _busy())
    llm = AnthropicLLM(
        "claude-haiku-5-5", client=client, backup=StreamingBackup(), sleep=waits.append
    )
    out = llm.chat([{"role": "user", "content": "hi"}], timeout_s=60.0)
    assert out.text == "from bedrock" and len(seen) == 2 and llm.backup_active()
