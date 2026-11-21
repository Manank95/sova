"""The direct Anthropic API chat provider (providers/llm/anthropic_api.py) with a fake SDK
client: no network, no API key, no AWS. Covers the request mapping (system blocks,
cache_control, effort, max_tokens, nothing the current models reject), the response mapping
(typed content blocks, usage split, stop reasons), model-id translation in both directions,
the Bedrock backup with its cooldown, embeddings on Bedrock Titan, the price rows and the
check-llm / doctor output. The key value must never reach a log line, a repr or stdout."""

from __future__ import annotations

import json
import logging
import os
import tempfile
from pathlib import Path
from types import SimpleNamespace

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from sova import cli, config
from sova.config import Settings
from sova.intelligence import cost, models
from sova.intelligence.llm_json import call_structured, merge_usage_by_model
from sova.ops import doctor
from sova.providers import llm as llm_pkg
from sova.providers.base import LLMProvider, LLMRefusal, LLMResponse
from sova.providers.llm import anthropic_api, describe_llm, get_llm_provider
from sova.providers.llm.anthropic_api import (
    AnthropicKeyMissing,
    AnthropicLLM,
    AnthropicRefusal,
    outage_reason,
)
from sova.providers.llm.bedrock import BedrockLLM
from sova.providers.llm.model_ids import (
    UnsupportedModelError,
    to_anthropic_model_id,
    to_bedrock_model_id,
)

SECRET = "sk-ant-test-DO-NOT-LEAK-0123456789"
BEDROCK_HAIKU_55 = "us.anthropic.claude-haiku-5-5"
BEDROCK_HAIKU_45 = "us.anthropic.claude-haiku-4-5-20251001-v1:0"


# ------------------------------------------------------------------- fakes
def _message(
    text="ok",
    *,
    stop_reason="end_turn",
    model="claude-haiku-5-5",
    thinking=True,
    usage=None,
    stop_details=None,
):
    content = []
    if thinking:  # Haiku 5.5: adaptive thinking on by default, text omitted, signature only
        content.append(SimpleNamespace(type="thinking", thinking="", signature="sig"))
    if text is not None:
        content.append(SimpleNamespace(type="text", text=text))
    return SimpleNamespace(
        content=content,
        model=model,
        stop_reason=stop_reason,
        stop_details=stop_details,
        usage=usage
        or SimpleNamespace(
            input_tokens=40,
            output_tokens=25,
            cache_read_input_tokens=9000,
            cache_creation_input_tokens=300,
        ),
    )


class FakeMessages:
    def __init__(self, script):
        self.script = list(script)  # each item: a message, or an exception to raise
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self.script.pop(0) if self.script else _message()
        if isinstance(item, BaseException):
            raise item
        return item


class FakeClient:
    def __init__(self, *script):
        self.messages = FakeMessages(script)


class FakeBackup(LLMProvider):
    """Stands in for BedrockLLM: records calls, answers as the Bedrock model it was asked for."""

    name = "bedrock"

    def __init__(self):
        self.calls: list[dict] = []
        self.embedded: list[list[str]] = []

    def chat(self, messages, model=None, temperature=None, max_tokens=None):
        self.calls.append({"messages": messages, "model": model, "max_tokens": max_tokens})
        return LLMResponse(text="from bedrock", model=model, tokens_in=7, tokens_out=3, raw={})

    def embed(self, texts):
        self.embedded.append(texts)
        return [[0.5] * 1024 for _ in texts]


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _status_error(cls, status, error_type="error"):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    body = {"type": "error", "error": {"type": error_type, "message": "nope"}}
    return cls("nope", response=httpx2.Response(status, request=request, json=body), body=body)


def _connection_error():
    return anthropic.APIConnectionError(
        request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    )


STATE_DIR = tempfile.mkdtemp(prefix="sova-llm-state-")  # never the repo's data/


@pytest.fixture(autouse=True)
def _fresh_outage_state():
    """The outage memory is process-wide by design; every test starts and ends clean."""
    anthropic_api.reset_outage_state()
    state_file = Path(STATE_DIR) / anthropic_api.STATE_FILENAME
    state_file.unlink(missing_ok=True)
    yield
    anthropic_api.reset_outage_state()
    state_file.unlink(missing_ok=True)


def _llm(*script, **kw):
    client = FakeClient(*script)
    kw.setdefault("embedder", FakeBackup())
    return AnthropicLLM("claude-haiku-5-5", client=client, **kw), client.messages


MESSAGES = [
    {"role": "system", "content": "shared skill pack", "cache": True},
    {"role": "system", "content": "role skill + schema"},
    {"role": "user", "content": "dossier"},
]


# --------------------------------------------------------- request mapping
def test_request_maps_system_blocks_cache_control_effort_and_max_tokens():
    llm, sent = _llm()
    llm.chat(MESSAGES)
    req = sent.calls[0]
    assert req["model"] == "claude-haiku-5-5"
    assert req["system"] == [
        {"type": "text", "text": "shared skill pack", "cache_control": {"type": "ephemeral"}},
        {"type": "text", "text": "role skill + schema"},  # the varying tail: no breakpoint
    ]
    assert req["messages"] == [{"role": "user", "content": [{"type": "text", "text": "dossier"}]}]
    assert req["output_config"] == {"effort": "low"}  # the configured default
    assert req["max_tokens"] == 8192  # no caller cap -> the provider default
    # Nothing Claude Haiku 5.5 rejects: no sampling parameters, no thinking budget.
    assert not {"temperature", "top_p", "top_k", "thinking"} & set(req)


def test_temperature_is_never_sent_and_a_caller_cap_gets_thinking_headroom():
    llm, sent = _llm()
    llm.chat(MESSAGES, temperature=0.0, max_tokens=2000)
    assert "temperature" not in sent.calls[0]
    assert sent.calls[0]["max_tokens"] == 2600 + 1024  # x1.3 (tokenizer) + thinking headroom


def test_same_role_messages_merge_and_empty_content_is_dropped():
    llm, sent = _llm()
    llm.chat(
        [
            {"role": "user", "content": "context", "cache": True},
            {"role": "user", "content": "question"},
            {"role": "assistant", "content": ""},  # a thinking-only reply echoed by a retry
            {"role": "user", "content": "try again"},
        ]
    )
    assert sent.calls[0]["messages"] == [
        {
            "role": "user",
            "content": [
                {"type": "text", "text": "context", "cache_control": {"type": "ephemeral"}},
                {"type": "text", "text": "question"},
                {"type": "text", "text": "try again"},
            ],
        }
    ]
    assert "system" not in sent.calls[0]
    assert sent.calls[0]["messages"][-1]["role"] == "user"  # never an assistant prefill


def test_at_most_four_cache_breakpoints_and_the_switch_turns_them_off():
    six = [{"role": "system", "content": f"block {i}", "cache": True} for i in range(6)]
    llm, sent = _llm()
    llm.chat([*six, {"role": "user", "content": "q"}])
    flagged = [i for i, b in enumerate(sent.calls[0]["system"]) if "cache_control" in b]
    assert flagged == [2, 3, 4, 5]  # the last four: each still covers the whole prefix

    off, sent_off = _llm(prompt_cache=False)
    off.chat(MESSAGES)
    assert all("cache_control" not in b for b in sent_off.calls[0]["system"])


def test_effort_is_a_setting_and_is_not_sent_to_models_without_it():
    llm, sent = _llm(effort="high")
    llm.chat(MESSAGES)
    llm.chat(MESSAGES, model=BEDROCK_HAIKU_45)  # an override typed in Bedrock's dialect
    assert sent.calls[0]["output_config"] == {"effort": "high"}
    assert sent.calls[1]["model"] == "claude-haiku-4-5-20251001"
    assert "output_config" not in sent.calls[1]  # Haiku 4.5 has no effort parameter

    default, sent_default = _llm(effort="")
    default.chat(MESSAGES)
    assert "output_config" not in sent_default.calls[0]  # blank = the model's default
    with pytest.raises(ValueError, match="SOVA_ANTHROPIC_EFFORT"):
        AnthropicLLM("claude-haiku-5-5", client=FakeClient(), effort="turbo")


# -------------------------------------------------------- response mapping
def test_response_takes_text_blocks_only_and_splits_usage():
    llm, _ = _llm(_message('{"a": 1}'))
    resp = llm.chat(MESSAGES)
    assert resp.text == '{"a": 1}'  # the leading thinking block is ignored
    assert resp.model == "claude-haiku-5-5"  # the id the API reports as billed
    assert (resp.tokens_in, resp.tokens_out) == (40, 25)  # input = the UNCACHED remainder
    assert (resp.cache_read_tokens, resp.cache_write_tokens) == (9000, 300)
    assert resp.context_tokens == 9340
    assert resp.raw == {"stopReason": "end_turn", "provider": "anthropic"}
    assert not resp.truncated


def test_max_tokens_stop_is_reported_as_truncated_and_call_structured_recovers():
    class Out(BaseModel):
        a: int

    # Thinking used the whole cap: no text block at all, then a complete reply.
    llm, sent = _llm(_message(None, stop_reason="max_tokens"), _message('{"a": 2}'))
    first = llm.chat(MESSAGES, max_tokens=50)
    assert first.truncated and first.text == ""

    llm, sent = _llm(_message(None, stop_reason="max_tokens"), _message('{"a": 2}'))
    result = call_structured(llm, Out, ["pack", "role"], "dossier", max_tokens=50)
    assert result.data.a == 2 and result.attempts == 2
    assert result.usage == {"input": 80, "output": 50, "cache_read": 18000, "cache_write": 600}
    retry = sent.calls[1]["messages"]
    assert [t["role"] for t in retry] == ["user"]  # the empty assistant echo was dropped
    assert "cut off at the output-token limit" in retry[0]["content"][-1]["text"]


def test_refusal_raises_and_never_uses_the_backup():
    backup = FakeBackup()
    refusal = _message(
        None,
        stop_reason="refusal",
        stop_details=SimpleNamespace(category="cyber", explanation="declined"),
    )
    llm, sent = _llm(refusal, backup=backup)
    with pytest.raises(AnthropicRefusal) as err:
        llm.chat(MESSAGES)
    assert err.value.category == "cyber" and "stop_reason=refusal" in str(err.value)
    assert backup.calls == [] and not llm.backup_active()


# ----------------------------------------------------- model-id translation
def test_model_ids_translate_both_ways():
    assert to_anthropic_model_id("claude-haiku-5-5") == "claude-haiku-5-5"
    assert to_anthropic_model_id(BEDROCK_HAIKU_55) == "claude-haiku-5-5"
    assert to_anthropic_model_id("anthropic.claude-opus-5-5") == "claude-opus-5-5"
    assert to_anthropic_model_id(BEDROCK_HAIKU_45) == "claude-haiku-4-5-20251001"
    assert to_anthropic_model_id("global.anthropic.claude-sonnet-5-5-v1") == "claude-sonnet-5-5"
    for not_claude in ("us.amazon.nova-lite-v1:0", "qwen3:8b", "amazon.titan-embed-text-v2:0"):
        with pytest.raises(UnsupportedModelError, match="sova agents set-model"):
            to_anthropic_model_id(not_claude)

    assert to_bedrock_model_id("claude-haiku-5-5", like=BEDROCK_HAIKU_55) == BEDROCK_HAIKU_55
    assert to_bedrock_model_id("claude-haiku-4-5", like=BEDROCK_HAIKU_55) == BEDROCK_HAIKU_45
    assert to_bedrock_model_id("claude-opus-5-5", like="eu.anthropic.x") == (
        "eu.anthropic.claude-opus-5-5"
    )
    assert to_bedrock_model_id("claude-haiku-5-5") == "anthropic.claude-haiku-5-5"  # no geo known
    for untouched in (BEDROCK_HAIKU_45, "us.amazon.nova-lite-v1:0", "prov-default"):
        assert to_bedrock_model_id(untouched, like=BEDROCK_HAIKU_55) == untouched


def test_non_claude_override_is_refused_not_sent_and_not_backed_up():
    backup = FakeBackup()
    llm, sent = _llm(backup=backup)
    with pytest.raises(UnsupportedModelError, match="not a Claude model"):
        llm.chat(MESSAGES, model="us.amazon.nova-lite-v1:0")
    assert sent.calls == [] and backup.calls == []


def test_bedrock_accepts_a_first_party_override():
    class Client:
        def converse(self, **kwargs):
            self.last = kwargs
            return {"output": {"message": {"content": [{"text": "hi"}]}}, "usage": {}}

    client = Client()
    bedrock = BedrockLLM(region="us-west-2", chat_model=BEDROCK_HAIKU_55, client=client)
    assert bedrock.chat(MESSAGES, model="claude-haiku-4-5").model == BEDROCK_HAIKU_45
    assert client.last["modelId"] == BEDROCK_HAIKU_45
    bedrock.chat(MESSAGES, model="us.amazon.nova-lite-v1:0")
    assert client.last["modelId"] == "us.amazon.nova-lite-v1:0"  # non-Claude ids untouched


def test_routing_shows_overrides_in_the_active_dialect():
    base = Settings(_env_file=None, llm_provider="anthropic")
    assert models.provider_default_model(base) == "claude-haiku-5-5"
    assert models.provider_model_id(BEDROCK_HAIKU_45, base) == "claude-haiku-4-5-20251001"
    assert models.provider_model_id("us.amazon.nova-lite-v1:0", base) == "us.amazon.nova-lite-v1:0"
    bedrock = base.model_copy(
        update={"llm_provider": "bedrock", "bedrock_model_id": BEDROCK_HAIKU_55}
    )
    assert models.provider_model_id("claude-haiku-5-5", bedrock) == BEDROCK_HAIKU_55
    assert models.provider_model_id("db-model", bedrock) == "db-model"
    assert (
        models.provider_model_id(
            "claude-haiku-5-5", base.model_copy(update={"llm_provider": "echo"})
        )
        == "claude-haiku-5-5"
    )


# ------------------------------------------------------------------ backup
def test_outage_falls_back_to_bedrock_with_a_cooldown(caplog):
    clock, backup = Clock(), FakeBackup()
    llm, sent = _llm(
        _connection_error(),
        _connection_error(),
        _message("back"),
        backup=backup,
        backup_model=BEDROCK_HAIKU_55,
        backup_cooldown_s=600,
        clock=clock,
    )
    with caplog.at_level(logging.INFO, logger="sova.providers.llm.anthropic_api"):
        first = llm.chat(MESSAGES, max_tokens=500)
    assert first.text == "from bedrock"
    assert first.model == BEDROCK_HAIKU_55  # the model billed, in Bedrock's dialect
    assert first.raw["provider"] == "bedrock" and first.raw["backup_for"] == "anthropic"
    assert first.raw["backup_requested"] == "claude-haiku-5-5"
    assert first.raw["backup_reason"] == "connection failure"
    assert first.raw["backup_kind"] == "transient"
    assert backup.calls[0]["model"] == BEDROCK_HAIKU_55
    assert backup.calls[0]["max_tokens"] == 500  # the caller's cap, without the headroom
    assert backup.calls[0]["messages"] is MESSAGES
    assert [r.levelname for r in caplog.records] == ["WARNING"]

    clock.t += 599  # inside the cooldown: Anthropic is not touched at all
    llm.chat(MESSAGES)
    llm.chat(MESSAGES)
    assert len(sent.calls) == 1 and len(backup.calls) == 3 and llm.backup_active()

    clock.t += 2  # cooldown over: one probe, still failing -> remembered again, quietly
    with caplog.at_level(logging.INFO, logger="sova.providers.llm.anthropic_api"):
        llm.chat(MESSAGES)
    assert len(sent.calls) == 2 and len(backup.calls) == 4
    assert caplog.records[-1].levelname == "INFO"

    clock.t += 601  # next probe succeeds: back on Anthropic, backup state cleared
    back = llm.chat(MESSAGES)
    assert back.text == "back" and back.raw["provider"] == "anthropic"
    assert len(sent.calls) == 3 and len(backup.calls) == 4 and not llm.backup_active()


@pytest.mark.parametrize(
    "exc",
    [
        _connection_error(),
        anthropic.APITimeoutError(
            request=httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        ),
        _status_error(anthropic.PermissionDeniedError, 403, "permission_error"),
        _status_error(anthropic.InternalServerError, 500, "api_error"),
        _status_error(anthropic.OverloadedError, 529, "overloaded_error"),
        _status_error(anthropic.RateLimitError, 429, "rate_limit_error"),
        _status_error(anthropic.PaymentRequiredError, 402, "billing_error"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_outages_fall_back(exc):
    backup = FakeBackup()
    llm, _ = _llm(exc, backup=backup, backup_model=BEDROCK_HAIKU_55)
    assert outage_reason(exc)
    assert llm.chat(MESSAGES).raw["provider"] == "bedrock"
    assert llm.backup_active()


@pytest.mark.parametrize(
    "exc",
    [
        _status_error(anthropic.BadRequestError, 400, "invalid_request_error"),
        _status_error(anthropic.NotFoundError, 404, "not_found_error"),
        _status_error(anthropic.UnprocessableEntityError, 422, "invalid_request_error"),
    ],
    ids=lambda e: type(e).__name__,
)
def test_caller_errors_surface_and_never_fall_back(exc):
    backup = FakeBackup()
    llm, _ = _llm(exc, backup=backup, backup_model=BEDROCK_HAIKU_55)
    assert outage_reason(exc) is None
    with pytest.raises(type(exc)):
        llm.chat(MESSAGES)
    assert backup.calls == [] and not llm.backup_active()


def test_missing_key_uses_the_backup_or_fails_clearly_without_one():
    backup = FakeBackup()
    llm = AnthropicLLM("claude-haiku-5-5", api_key=None, backup=backup, backup_model="us.x")
    resp = llm.chat(MESSAGES)
    assert resp.raw["backup_reason"] == "no API key" and len(backup.calls) == 1

    alone = AnthropicLLM("claude-haiku-5-5", api_key="")
    with pytest.raises(AnthropicKeyMissing, match="ANTHROPIC_API_KEY"):
        alone.chat(MESSAGES)


def test_outage_without_a_backup_raises_the_sdk_error():
    llm, _ = _llm(_connection_error(), backup=None)
    with pytest.raises(anthropic.APIConnectionError):
        llm.chat(MESSAGES)


def test_backup_through_the_real_bedrock_adapter_reports_the_model_billed():
    """Anthropic down AND Bedrock not entitled to Haiku 5.5 (ledger B33): the reply is
    billed on Bedrock's Haiku 4.5 and the response says so."""

    class Entitlement(Exception):
        response = {
            "Error": {
                "Code": "AccessDeniedException",
                "Message": "anthropic.claude-haiku-5-5 is not available for this account.",
            }
        }

    class Client:
        def __init__(self):
            self.model_ids = []

        def converse(self, **kwargs):
            self.model_ids.append(kwargs["modelId"])
            if kwargs["modelId"] == BEDROCK_HAIKU_55:
                raise Entitlement()
            return {
                "output": {"message": {"content": [{"text": "hi"}]}},
                "usage": {"inputTokens": 5, "outputTokens": 1},
                "stopReason": "end_turn",
            }

    client = Client()
    bedrock = BedrockLLM(
        region="us-west-2",
        chat_model=BEDROCK_HAIKU_55,
        client=client,
        fallback_model=BEDROCK_HAIKU_45,
    )
    llm, _ = _llm(_connection_error(), backup=bedrock, backup_model=BEDROCK_HAIKU_55)
    resp = llm.chat(MESSAGES)
    assert client.model_ids == [BEDROCK_HAIKU_55, BEDROCK_HAIKU_45]
    assert resp.model == BEDROCK_HAIKU_45 and resp.raw["fallback_from"] == BEDROCK_HAIKU_55
    assert resp.raw["provider"] == "bedrock" and resp.raw["backup_for"] == "anthropic"
    assert cost.price_for(resp.model)[0].input == 1.00  # the ledger prices the model billed


# -------------------------------------------------------------- embeddings
def test_embeddings_go_to_bedrock_never_to_anthropic():
    embedder = FakeBackup()
    llm, sent = _llm(embedder=embedder)
    vecs = llm.embed(["crude oil supply shock"])
    assert len(vecs[0]) == 1024 and embedder.embedded == [["crude oil supply shock"]]
    assert sent.calls == []
    with pytest.raises(RuntimeError, match="no embedding endpoint"):
        AnthropicLLM("claude-haiku-5-5", client=FakeClient()).embed(["x"])


# ------------------------------------------------------- factory + secrets
class _StubBedrock(FakeBackup):
    def __init__(self, **kwargs):
        super().__init__()
        self.kwargs = kwargs


def _anthropic_settings(**update):
    base = Settings(
        _env_file=None, llm_provider="anthropic", aws_region="us-west-2", data_dir=STATE_DIR
    )
    return base.model_copy(update=update) if update else base


def test_factory_wires_bedrock_for_embeddings_and_backup(monkeypatch):
    monkeypatch.setattr(llm_pkg, "BedrockLLM", _StubBedrock)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    llm = get_llm_provider(_anthropic_settings())
    assert isinstance(llm, AnthropicLLM) and llm.name == "anthropic"
    assert llm._embedder is llm._backup and isinstance(llm._embedder, _StubBedrock)
    assert llm._embedder.kwargs["embed_model"] == "amazon.titan-embed-text-v2:0"
    assert llm._embedder.kwargs["region"] == "us-west-2"
    assert llm._chat_model == "claude-haiku-5-5" and llm._effort == "low"

    off = get_llm_provider(_anthropic_settings(anthropic_backup_bedrock=False))
    assert off._backup is None and isinstance(off._embedder, _StubBedrock)
    unconfigured = get_llm_provider(_anthropic_settings(bedrock_model_id=""))
    assert unconfigured._backup is None


def test_the_key_never_appears_in_repr_logs_or_errors(monkeypatch, caplog):
    monkeypatch.setattr(llm_pkg, "BedrockLLM", _StubBedrock)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    llm = get_llm_provider(_anthropic_settings())
    llm._client = FakeClient(_status_error(anthropic.AuthenticationError, 401))
    with caplog.at_level(logging.DEBUG):
        resp = llm.chat(MESSAGES)
    seen = [repr(llm), str(llm), caplog.text, repr(resp), repr(_anthropic_settings())]
    seen.append(str(describe_llm(_anthropic_settings())))
    assert "api_key=set" in repr(llm)
    assert all(SECRET not in text for text in seen)


def test_export_puts_the_key_from_dotenv_into_the_environment(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text(
        f"ANTHROPIC_API_KEY={SECRET}\nANTHROPIC_BASE_URL=http://x\nSOVA_LLM_PROVIDER=anthropic\n"
    )
    monkeypatch.setattr(config, "REPO_ROOT", tmp_path)
    monkeypatch.chdir(tmp_path)
    for name in ("ANTHROPIC_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    config._export_aws_env()
    assert os.environ["ANTHROPIC_API_KEY"] == SECRET
    assert "ANTHROPIC_BASE_URL" not in os.environ  # only the key, nothing else ANTHROPIC_*

    monkeypatch.setenv("ANTHROPIC_API_KEY", "from-the-shell")
    config._export_aws_env()
    assert os.environ["ANTHROPIC_API_KEY"] == "from-the-shell"  # the shell still wins


# --------------------------------------------------- check-llm and doctor
def test_describe_llm_states_chat_embed_key_and_backup():
    s = _anthropic_settings()
    info = describe_llm(s, {"ANTHROPIC_API_KEY": SECRET})
    assert info["chat"] == "anthropic claude-haiku-5-5 (effort low)"
    assert info["embed"].startswith("bedrock amazon.titan-embed-text-v2:0 (us-west-2)")
    assert info["key_env"] == "ANTHROPIC_API_KEY" and info["key_present"] is True
    assert info["backup"].startswith("on: bedrock answers with the requested model")
    assert "us.anthropic.claude-haiku-5-5" in info["backup"] and info["state"] is None
    assert describe_llm(s, {})["key_present"] is False
    off = describe_llm(_anthropic_settings(anthropic_backup_bedrock=False), {})
    assert off["backup"].startswith("off")
    bedrock = describe_llm(Settings(_env_file=None), {})
    assert bedrock["key_env"] is None and bedrock["chat"].startswith("bedrock ")


def test_check_llm_reports_providers_key_name_and_backup_use(monkeypatch, capsys):
    backup = FakeBackup()
    provider = AnthropicLLM(
        "claude-haiku-5-5",
        client=FakeClient(_message("ready"), _connection_error()),
        embedder=backup,
        backup=backup,
        backup_model=BEDROCK_HAIKU_55,
    )
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    monkeypatch.setattr(cli, "get_settings", _anthropic_settings)
    monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda settings: provider)

    assert cli.cmd_check_llm(SimpleNamespace()) == 0
    out = capsys.readouterr().out
    assert "provider=anthropic" in out
    assert "chat   via anthropic claude-haiku-5-5 (effort low)" in out
    assert "embed  via bedrock amazon.titan-embed-text-v2:0" in out
    assert "key    ANTHROPIC_API_KEY present" in out
    assert "backup on: bedrock" in out
    assert "chat  OK   model=claude-haiku-5-5" in out and "WARN" not in out
    assert "embed OK   dim=1024" in out

    assert cli.cmd_check_llm(SimpleNamespace()) == 0  # second call: Anthropic unreachable
    out2 = capsys.readouterr().out
    assert "WARN  anthropic did NOT answer (connection failure)" in out2
    assert f"billed there as {BEDROCK_HAIKU_55}" in out2
    assert SECRET not in out + out2

    monkeypatch.delenv("ANTHROPIC_API_KEY")
    cli.cmd_check_llm(SimpleNamespace())
    assert "key    ANTHROPIC_API_KEY MISSING" in capsys.readouterr().out


def test_doctor_env_rows_for_the_anthropic_provider(tmp_path):
    def rows(env_text, environ=None, **update):
        repo = tmp_path / f"repo{len(list(tmp_path.iterdir()))}"
        repo.mkdir()
        (repo / ".env").write_text(env_text)
        ctx = doctor.DoctorContext(
            settings=_anthropic_settings(**update), repo=repo, environ=environ or {}
        )
        return {c.name: c for c in doctor.check_env(ctx)}

    ok = rows(f"ANTHROPIC_API_KEY={SECRET}\nAWS_PROFILE=sova-worker\n")
    assert ok["anthropic key"].status == "OK" and ".env" in ok["anthropic key"].detail
    assert ok["llm chat"].detail == "anthropic claude-haiku-5-5 (effort low)"
    assert ok["llm backup"].detail.startswith("on: bedrock")
    assert ok["aws creds"].status == "OK" and "Titan embeddings" in ok["aws creds"].detail
    assert ok["bedrock"].status == "OK"  # still needed: embeddings + backup
    assert all(SECRET not in f"{c.detail} {c.hint}" for c in ok.values())

    missing = rows("AWS_PROFILE=sova-worker\n")
    assert missing["anthropic key"].status == "WARN"  # the backup answers meanwhile
    assert "Bedrock backup" in missing["anthropic key"].detail
    no_backup = rows("AWS_PROFILE=sova-worker\n", anthropic_backup_bedrock=False)
    assert no_backup["anthropic key"].status == "FAIL"
    assert no_backup["llm backup"].detail.startswith("off")
    no_aws = rows(f"ANTHROPIC_API_KEY={SECRET}\n")
    assert no_aws["aws creds"].status == "FAIL"  # embeddings would have nowhere to go


def test_doctor_llm_probe_on_anthropic(tmp_path, monkeypatch):
    backup = FakeBackup()

    def provider(*script):
        return AnthropicLLM(
            "claude-haiku-5-5",
            client=FakeClient(*script),
            embedder=backup,
            backup=backup,
            backup_model=BEDROCK_HAIKU_55,
        )

    ctx = doctor.DoctorContext(settings=_anthropic_settings(), repo=tmp_path, environ={})
    assert doctor.check_llm(ctx)[0].status == "SKIP"
    ctx.llm = True
    monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda s: provider(_message("ready")))
    row = doctor.check_llm(ctx)[0]
    assert (row.name, row.status) == ("llm call", "OK")
    assert "chat anthropic claude-haiku-5-5 ok; embed bedrock dim 1024" in row.detail
    monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda s: provider(_connection_error()))
    row = doctor.check_llm(ctx)[0]
    assert row.status == "WARN" and "bedrock backup" in row.detail
    anthropic_api.reset_outage_state()  # same process: the outage above is remembered
    denied = _status_error(anthropic.AuthenticationError, 401, "authentication_error")
    monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda s: provider(denied))
    row = doctor.check_llm(ctx)[0]
    assert row.status == "FAIL" and "401" in row.detail  # a rejected key is not a WARN
    anthropic_api.reset_outage_state()
    bad = _status_error(anthropic.NotFoundError, 404, "not_found_error")
    monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda s: provider(bad))
    assert doctor.check_llm(ctx)[0].status == "FAIL"


# ------------------------------------------------------------------ prices
def test_first_party_ids_price_at_the_anthropic_list_not_the_bedrock_placeholder():
    haiku, known = cost.price_for("claude-haiku-5-5")
    assert known
    assert (haiku.input, haiku.output, haiku.cache_read, haiku.cache_write) == (
        0.10,
        0.50,
        0.01,
        0.125,
    )
    assert cost.price_for("claude-haiku-4-5-20251001")[0].input == 1.00
    sonnet = cost.price_for("claude-sonnet-5-5")[0]
    assert (sonnet.input, sonnet.output, sonnet.cache_read, sonnet.cache_write) == (
        2.00,
        10.00,
        0.10,
        2.50,
    )
    opus = cost.price_for("claude-opus-5-5")[0]
    assert (opus.input, opus.output, opus.cache_read, opus.cache_write) == (4.00, 20.00, 0.20, 5.00)
    # Bedrock ids keep their own rows: the Haiku 5.5 placeholder stays at Haiku 4.5 rates.
    for bedrock_id in (BEDROCK_HAIKU_55, "anthropic.claude-haiku-5-5"):
        price = cost.price_for(bedrock_id)[0]
        assert price.input == 1.00 and "placeholder" in price.label.lower()
    # A first-party id without its own row still falls through to the shared table.
    assert cost.price_for("claude-opus-4-8")[0].input == 5.00


def test_haiku_5_5_long_prompt_rate_is_per_request_never_from_summed_tokens():
    # One triage run: ten 15-event calls, ~15k prompt tokens each, 150k in total. No
    # single request is near 100K, so the run prices on the lower card.
    run_sum = {"input": 20_000, "output": 12_000, "cache_read": 125_000, "cache_write": 5_000}
    flat = (20_000 * 0.10 + 12_000 * 0.50 + 125_000 * 0.01 + 5_000 * 0.125) / 1e6
    assert cost.estimate_cost_usd(run_sum, "claude-haiku-5-5") == pytest.approx(flat)
    assert cost.estimate_cost_usd({"input": 5_000_000}, "claude-haiku-5-5") == pytest.approx(0.5)

    # The same run recorded per call by call_structured + merge_usage_by_model.
    by_model: dict = {}
    for _ in range(10):
        one = {"input": 2_000, "output": 1_200, "cache_read": 12_500, "cache_write": 500}
        merge_usage_by_model(
            by_model, {"claude-haiku-5-5": one | {"calls": 1, "max_prompt": 15_000}}
        )
    merged = by_model["claude-haiku-5-5"]
    assert merged["calls"] == 10 and merged["max_prompt"] == 15_000  # a maximum, not a sum
    assert merged["input"] + merged["cache_read"] + merged["cache_write"] == 150_000
    assert cost.estimate_cost_usd(merged, "claude-haiku-5-5") == pytest.approx(flat)

    # Only a request that itself exceeded 100K (cache reads and writes count) pays 5x.
    long_call = {"input": 1_000, "output": 1_000, "cache_read": 98_000, "cache_write": 2_000}
    base = (1_000 * 0.10 + 1_000 * 0.50 + 98_000 * 0.01 + 2_000 * 0.125) / 1e6
    assert cost.estimate_cost_usd(long_call | {"max_prompt": 101_000}, "claude-haiku-5-5") == (
        pytest.approx(5 * base)
    )
    assert cost.estimate_cost_usd(long_call | {"max_prompt": 100_000}, "claude-haiku-5-5") == (
        pytest.approx(base)  # "up to 100,000 tokens" is the lower card
    )
    # Flat-priced models ignore prompt length altogether.
    assert (
        cost.estimate_cost_usd({"input": 1_000_000, "max_prompt": 900_000}, BEDROCK_HAIKU_45) == 1.0
    )


def test_ledger_prices_each_model_of_a_run_that_straddled_the_backup():
    settings = _anthropic_settings()
    usage = {"input": 1_000_000, "output": 0, "cache_read": 0, "cache_write": 0}
    by_model = {
        "claude-haiku-5-5": usage | {"calls": 6, "max_prompt": 15_000},
        BEDROCK_HAIKU_45: usage | {"calls": 4, "max_prompt": 15_000},
    }
    run = SimpleNamespace(
        output={"_model": "claude-haiku-5-5", "_usage": usage, "_usage_by_model": by_model},
        tokens_in=None,
        tokens_out=None,
    )
    parts = cost.run_parts(run, None, settings)
    assert [m for m, _ in parts] == ["claude-haiku-5-5", BEDROCK_HAIKU_45]
    priced = [cost.estimate_cost_usd(u, m, settings=settings) for m, u in parts]
    assert priced == [pytest.approx(0.10), pytest.approx(1.00)]  # each at its own rate
    # A run without the per-model record prices as before: one model, the run's `_usage`.
    plain = SimpleNamespace(
        output={"_model": "x", "_usage": usage}, tokens_in=None, tokens_out=None
    )
    assert cost.run_parts(plain, None, settings) == [("x", usage)]


# ------------------------------------------- per-model usage out of call_structured
class _Out(BaseModel):
    a: int


def test_call_structured_records_per_model_usage_and_backup_use():
    backup = FakeBackup()
    backup.chat = lambda messages, model=None, temperature=None, max_tokens=None: LLMResponse(
        text='{"a": 5}', model=model, tokens_in=70, tokens_out=9, raw={}
    )
    # Attempt 1: Anthropic answers with invalid JSON. Attempt 2: Anthropic is down.
    llm, _ = _llm(
        _message("not json"), _connection_error(), backup=backup, backup_model=BEDROCK_HAIKU_55
    )
    result = call_structured(llm, _Out, ["pack", "role"], "dossier")
    assert result.data.a == 5 and result.backup_used
    assert result.model == BEDROCK_HAIKU_55  # the model of the attempt that answered
    assert result.usage_by_model == {
        "claude-haiku-5-5": {
            "input": 40,
            "output": 25,
            "cache_read": 9000,
            "cache_write": 300,
            "calls": 1,
            "max_prompt": 9340,
        },
        BEDROCK_HAIKU_55: {
            "input": 70,
            "output": 9,
            "cache_read": 0,
            "cache_write": 0,
            "calls": 1,
            "max_prompt": 70,
        },
    }
    assert result.usage["input"] == 110  # the existing sum is unchanged

    plain, _ = _llm(_message('{"a": 1}'))
    ok = call_structured(plain, _Out, "sys", "user")
    assert not ok.backup_used and list(ok.usage_by_model) == ["claude-haiku-5-5"]


def test_refusal_is_provider_neutral_and_carries_what_it_cost():
    refusal = _message(None, stop_reason="refusal", stop_details=SimpleNamespace(category="bio"))
    llm, sent = _llm(_message("not json"), refusal)
    with pytest.raises(LLMRefusal) as err:  # sova.providers.base - no adapter import needed
        call_structured(llm, _Out, "sys", "user")
    assert len(sent.calls) == 2  # the refusal itself is not retried
    assert err.value.category == "bio" and err.value.provider == "anthropic"
    assert err.value.usage == {"input": 40, "output": 25, "cache_read": 9000, "cache_write": 300}
    row = err.value.usage_by_model["claude-haiku-5-5"]  # the refused call + the first attempt
    assert (row["calls"], row["input"], row["output"]) == (2, 80, 50)


# ------------------------------------------------ max_tokens for callers' caps
def test_caller_caps_are_scaled_for_the_tokenizer_then_get_headroom():
    llm, sent = _llm()
    llm.chat(MESSAGES, max_tokens=1000)
    llm.chat(MESSAGES, max_tokens=2500)  # themes
    llm.chat(MESSAGES, max_tokens=1000, model="claude-haiku-4-5")  # old tokenizer: no scaling
    assert [c["max_tokens"] for c in sent.calls] == [2324, 4274, 2024]
    unscaled, sent_unscaled = _llm(max_tokens_scale=1.0, max_tokens_headroom=0)
    unscaled.chat(MESSAGES, max_tokens=1000)
    assert sent_unscaled.calls[0]["max_tokens"] == 1000


# ------------------------------------- process-wide outage memory + state file
def test_an_outage_found_by_one_provider_instance_protects_the_next():
    """The worker builds a provider per job step: triage discovers the outage (after the
    SDK's retries), themes and the swarm must go straight to the backup."""
    clock, backup = Clock(), FakeBackup()
    kw = dict(backup=backup, backup_model=BEDROCK_HAIKU_55, backup_cooldown_s=600, clock=clock)
    triage, triage_sent = _llm(_connection_error(), **kw)
    assert triage.chat(MESSAGES).raw["provider"] == "bedrock"
    assert len(triage_sent.calls) == 1

    themes, themes_sent = _llm(_message("never reached"), **kw)  # a NEW instance
    assert themes.backup_active()
    resp = themes.chat(MESSAGES)
    assert resp.raw["provider"] == "bedrock" and resp.raw["backup_reason"] == "connection failure"
    assert themes_sent.calls == []  # Anthropic was not touched: no second wait

    clock.t += 601  # cooldown over: the next instance probes, succeeds, clears it for all
    swarm, swarm_sent = _llm(_message("back"), **kw)
    assert swarm.chat(MESSAGES).raw["provider"] == "anthropic" and len(swarm_sent.calls) == 1
    assert not triage.backup_active() and not themes.backup_active()


def test_rejected_key_is_loud_persisted_and_fails_doctor_until_a_call_succeeds(
    tmp_path, monkeypatch, caplog, capsys
):
    monkeypatch.setattr(llm_pkg, "BedrockLLM", _StubBedrock)
    monkeypatch.setenv("ANTHROPIC_API_KEY", SECRET)
    settings = _anthropic_settings()
    state_file = Path(STATE_DIR) / anthropic_api.STATE_FILENAME
    (tmp_path / ".env").write_text(f"ANTHROPIC_API_KEY={SECRET}\nAWS_PROFILE=sova-worker\n")

    def doctor_rows():
        ctx = doctor.DoctorContext(settings=settings, repo=tmp_path, environ={})
        return {c.name: c for c in doctor.check_env(ctx)}

    assert "anthropic state" not in doctor_rows()  # nothing recorded yet

    llm = get_llm_provider(settings)
    llm._client = FakeClient(
        _status_error(anthropic.AuthenticationError, 401, "authentication_error"),
        _status_error(anthropic.AuthenticationError, 401, "authentication_error"),
    )
    with caplog.at_level(logging.INFO, logger="sova.providers.llm.anthropic_api"):
        resp = llm.chat(MESSAGES)
    assert resp.raw["provider"] == "bedrock" and resp.raw["backup_kind"] == "auth"  # backup kept
    assert [r.levelname for r in caplog.records] == ["ERROR"]  # not a quiet WARNING
    state = json.loads(state_file.read_text())
    assert (state["status"], state["kind"], state["backup"]) == ("down", "auth", "bedrock")
    assert SECRET not in state_file.read_text() + caplog.text

    rows = doctor_rows()  # plain `sova doctor`: no network call, key row still says present
    assert rows["anthropic key"].status == "OK"
    assert rows["anthropic state"].status == "FAIL"
    assert "401" in rows["anthropic state"].detail and "backup" in rows["anthropic state"].detail

    # check-llm: says so up front, and exits 1 when the reply came via the backup for auth.
    anthropic_api.reset_outage_state()  # a new CLI process has no in-memory cooldown
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(llm_pkg, "get_llm_provider", lambda s: llm)
    assert cli.cmd_check_llm(SimpleNamespace()) == 1
    out = capsys.readouterr().out
    assert "state  last Anthropic attempt FAILED" in out and "FAIL  Anthropic rejected" in out
    assert SECRET not in out

    # The key is fixed: the first successful call (in any process) clears the record.
    anthropic_api.reset_outage_state()
    fixed = get_llm_provider(settings)
    fixed._client = FakeClient(_message("ready"))
    assert fixed.chat(MESSAGES).raw["provider"] == "anthropic"
    assert json.loads(state_file.read_text())["status"] == "ok"
    assert doctor_rows()["anthropic state"].status == "OK"


def test_a_passing_outage_is_a_doctor_warn_not_a_fail(tmp_path, monkeypatch):
    monkeypatch.setattr(llm_pkg, "BedrockLLM", _StubBedrock)
    settings = _anthropic_settings()
    (tmp_path / ".env").write_text("AWS_PROFILE=sova-worker\n")
    llm = get_llm_provider(settings)
    llm._client = FakeClient(_status_error(anthropic.OverloadedError, 529, "overloaded_error"))
    llm.chat(MESSAGES)
    ctx = doctor.DoctorContext(settings=settings, repo=tmp_path, environ={})
    row = {c.name: c for c in doctor.check_env(ctx)}["anthropic state"]
    assert row.status == "WARN" and "529" in row.detail


# ------------------------------------------- the real SDK over a mock transport
def test_real_sdk_accepts_the_request_and_its_typed_response_maps(monkeypatch):
    """The fakes above are only as good as their shape: here the real `anthropic` client
    serializes the request and parses a wire-format response (httpx2 MockTransport, no
    network), so a parameter the installed SDK rejects or a renamed response field fails."""
    import json

    seen: dict = {}

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen["url"] = str(request.url)
        seen["headers"] = dict(request.headers)
        seen["body"] = json.loads(request.content)
        return httpx2.Response(
            200,
            json={
                "id": "msg_test",
                "type": "message",
                "role": "assistant",
                "model": "claude-haiku-5-5",
                "content": [
                    {"type": "thinking", "thinking": "", "signature": "sig"},
                    {"type": "text", "text": '{"ok": true}'},
                ],
                "stop_reason": "end_turn",
                "stop_sequence": None,
                "usage": {
                    "input_tokens": 11,
                    "output_tokens": 7,
                    "cache_read_input_tokens": 5000,
                    "cache_creation_input_tokens": 0,
                },
            },
        )

    client = anthropic.Anthropic(
        api_key=SECRET,
        max_retries=0,
        http_client=anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler)),
    )
    llm = AnthropicLLM("claude-haiku-5-5", client=client, embedder=FakeBackup())
    resp = llm.chat(MESSAGES, max_tokens=900)

    assert seen["url"].endswith("/v1/messages")
    # The key travels in exactly one auth header (SDK 2.x: Authorization; 1.x: x-api-key).
    carriers = [name for name, value in seen["headers"].items() if SECRET in value]
    assert len(carriers) == 1 and carriers[0] in ("authorization", "x-api-key")
    assert seen["headers"]["anthropic-version"]
    body = seen["body"]
    assert body["model"] == "claude-haiku-5-5" and body["max_tokens"] == 2194
    assert body["output_config"] == {"effort": "low"}
    assert body["system"][0]["cache_control"] == {"type": "ephemeral"}
    assert not {"temperature", "top_p", "top_k", "thinking", "stream"} & set(body)
    assert resp.text == '{"ok": true}' and resp.model == "claude-haiku-5-5"
    assert (resp.tokens_in, resp.tokens_out, resp.cache_read_tokens, resp.cache_write_tokens) == (
        11,
        7,
        5000,
        0,
    )
    assert SECRET not in repr(resp) + repr(llm)


def test_doctor_warns_a_week_before_the_api_key_expires():
    from datetime import date

    from sova.ops.doctor import _anthropic_key_row

    row = _anthropic_key_row("2027-01-04", ".env", date(2026, 12, 30))
    assert row.status == "WARN" and "expires in 5 day(s)" in row.detail
    assert _anthropic_key_row("2027-01-04", ".env", date(2026, 12, 5)).status == "OK"
