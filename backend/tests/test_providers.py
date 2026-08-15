from decimal import Decimal

import pytest

from sova.providers.base import (
    LiveTradingLockedError,
    OrderRequest,
    assert_paper_mode,
)
from sova.providers.broker.paper import SimulatedPaperBroker
from sova.providers.llm.echo import EchoLLM
from sova.providers.scheduler.local import LocalScheduler


def test_echo_llm_chat_and_deterministic_embeddings():
    llm = EchoLLM(embedding_dim=1024)
    resp = llm.chat([{"role": "user", "content": "hello"}])
    assert resp.text == "ECHO: hello"

    first, second = llm.embed(["oil supply shock"]), llm.embed(["oil supply shock"])
    assert len(first[0]) == 1024
    assert first == second  # stable across calls -> reproducible tests


class _FakeBedrockClient:
    """Stub of boto3 bedrock-runtime for offline tests (no AWS creds needed)."""

    def converse(self, **kwargs):
        self.last_converse = kwargs
        return {
            "output": {"message": {"content": [{"text": "bedrock says hi"}]}},
            "usage": {"inputTokens": 12, "outputTokens": 4},
            "stopReason": "end_turn",
        }

    def invoke_model(self, **kwargs):
        import io
        import json

        self.last_invoke = kwargs
        dim = json.loads(kwargs["body"])["dimensions"]
        return {"body": io.BytesIO(json.dumps({"embedding": [0.1] * dim}).encode())}


def test_bedrock_llm_chat_and_embed_via_stub():
    from sova.providers.llm.bedrock import BedrockLLM

    fake = _FakeBedrockClient()
    llm = BedrockLLM(region="us-east-1", chat_model="test-model", client=fake)

    resp = llm.chat(
        [
            {"role": "system", "content": "be brief"},
            {"role": "user", "content": "hello"},
        ]
    )
    assert resp.text == "bedrock says hi"
    assert resp.tokens_in == 12
    # system prompts route to the Converse `system` field, not messages
    assert fake.last_converse["system"] == [{"text": "be brief"}]
    assert all(m["role"] != "system" for m in fake.last_converse["messages"])
    # no explicit temperature -> no inferenceConfig (newest models reject it)
    assert "inferenceConfig" not in fake.last_converse

    vecs = llm.embed(["oil supply shock"])
    assert len(vecs[0]) == 1024


def test_paper_broker_fills_with_slippage():
    broker = SimulatedPaperBroker(price_fn=lambda _s: Decimal("100"), slippage_bps=Decimal("10"))
    buy = broker.submit_order(OrderRequest("TEST", "buy", Decimal("5")))
    assert buy.status == "filled"
    assert buy.fills[0].price == Decimal("100.1")  # pays the slippage

    sell = broker.submit_order(OrderRequest("TEST", "sell", Decimal("2")))
    assert sell.fills[0].price == Decimal("99.9")
    assert broker.get_positions()["TEST"] == Decimal("3")


def test_paper_broker_limit_order_not_marketable_stays_open():
    broker = SimulatedPaperBroker(price_fn=lambda _s: Decimal("100"))
    result = broker.submit_order(
        OrderRequest("TEST", "buy", Decimal("1"), order_type="limit", limit_price=Decimal("90"))
    )
    assert result.status == "submitted"
    assert result.fills == []


def test_live_mode_is_hard_gated_everywhere():
    with pytest.raises(LiveTradingLockedError):
        assert_paper_mode("live")

    broker = SimulatedPaperBroker(price_fn=lambda _s: Decimal("100"))
    with pytest.raises(LiveTradingLockedError):
        broker.submit_order(OrderRequest("TEST", "buy", Decimal("1"), mode="live"))


def test_scheduler_registers_cron_jobs():
    scheduler = LocalScheduler()
    scheduler.add_cron_job("noop", "*/5 * * * *", lambda: None)
    scheduler.start()
    scheduler.shutdown()


def test_bedrock_retries_transient_model_error_then_succeeds(monkeypatch):
    """ModelErrorException (HTTP 424) is transient but not retried by botocore; one
    occurrence must not fail the call (it aborted a whole 5-minute embed run once)."""
    from botocore.exceptions import ClientError

    from sova.providers.llm import bedrock as bedrock_mod
    from sova.providers.llm.bedrock import BedrockLLM

    class Flaky(_FakeBedrockClient):
        calls = 0

        def invoke_model(self, **kwargs):
            self.calls += 1
            if self.calls == 1:
                raise ClientError(
                    {"Error": {"Code": "ModelErrorException", "Message": "unexpected error"}},
                    "InvokeModel",
                )
            return super().invoke_model(**kwargs)

    slept: list[float] = []
    monkeypatch.setattr(bedrock_mod, "_sleep", slept.append)
    llm = BedrockLLM(region="us-east-1", chat_model="m", client=Flaky())
    assert len(llm.embed(["x"])[0]) == 1024
    assert slept == [1.0]


def test_bedrock_does_not_retry_non_transient_errors():
    from botocore.exceptions import ClientError

    from sova.providers.llm.bedrock import BedrockLLM

    class Denied(_FakeBedrockClient):
        def invoke_model(self, **kwargs):
            raise ClientError(
                {"Error": {"Code": "AccessDeniedException", "Message": "no"}}, "InvokeModel"
            )

    llm = BedrockLLM(region="us-east-1", chat_model="m", client=Denied())
    with pytest.raises(ClientError):
        llm.embed(["x"])


def test_bedrock_places_cache_points_and_merges_same_role_blocks():
    """Prompt caching: `cache: True` on a message becomes a Converse cachePoint block;
    consecutive same-role messages become one turn with several blocks."""
    from sova.providers.llm.bedrock import BedrockLLM

    fake = _FakeBedrockClient()
    llm = BedrockLLM(region="us-east-1", chat_model="us.anthropic.claude-haiku-4-5", client=fake)
    llm.chat(
        [
            {"role": "system", "content": "baseline skills", "cache": True},
            {"role": "system", "content": "role skill"},
            {"role": "user", "content": "pack", "cache": True},
            {"role": "user", "content": "task"},
        ]
    )
    sent = fake.last_converse
    assert sent["system"] == [
        {"text": "baseline skills"},
        {"cachePoint": {"type": "default"}},
        {"text": "role skill"},
    ]
    assert len(sent["messages"]) == 1 and sent["messages"][0]["role"] == "user"
    assert sent["messages"][0]["content"] == [
        {"text": "pack"},
        {"cachePoint": {"type": "default"}},
        {"text": "task"},
    ]


def test_bedrock_skips_cache_points_for_models_without_caching_and_reads_usage():
    from sova.providers.llm.bedrock import BedrockLLM, supports_prompt_cache

    assert supports_prompt_cache("us.anthropic.claude-haiku-4-5-20251001-v1:0")
    assert supports_prompt_cache("amazon.nova-pro-v1:0")
    assert not supports_prompt_cache("meta.llama3-70b-instruct-v1:0")

    class Cached(_FakeBedrockClient):
        def converse(self, **kwargs):
            out = super().converse(**kwargs)
            out["usage"] = {
                "inputTokens": 900,
                "outputTokens": 40,
                "cacheReadInputTokens": 13000,
                "cacheWriteInputTokens": 0,
            }
            return out

    fake = Cached()
    llm = BedrockLLM(region="us-east-1", chat_model="meta.llama3-70b-instruct-v1:0", client=fake)
    resp = llm.chat(
        [{"role": "system", "content": "s", "cache": True}, {"role": "user", "content": "u"}]
    )
    assert fake.last_converse["system"] == [{"text": "s"}]  # no cachePoint for llama
    assert (resp.tokens_in, resp.cache_read_tokens, resp.cache_write_tokens) == (900, 13000, 0)
    assert resp.context_tokens == 13900

    # disabled by configuration -> never emit cachePoint even for Claude
    off = BedrockLLM(
        region="r", chat_model="us.anthropic.claude-haiku-4-5", client=fake, prompt_cache=False
    )
    off.chat([{"role": "system", "content": "s", "cache": True}, {"role": "user", "content": "u"}])
    assert fake.last_converse["system"] == [{"text": "s"}]


# --- account-entitlement fallback (Haiku 5.5 "not available for this account", 2026-11-01) ---


class _EntitlementClient(_FakeBedrockClient):
    """Refuses `blocked` model ids the way Bedrock refuses an un-entitled model."""

    def __init__(self, blocked: set[str]):
        self.blocked = blocked
        self.calls: list[str] = []

    def converse(self, **kwargs):
        from botocore.exceptions import ClientError

        self.calls.append(kwargs["modelId"])
        if kwargs["modelId"] in self.blocked:
            raise ClientError(
                {
                    "Error": {
                        "Code": "AccessDeniedException",
                        "Message": f"{kwargs['modelId']} is not available for this account. "
                        "For additional access options, contact AWS Sales at https://aws.amazon.com/",
                    }
                },
                "Converse",
            )
        return super().converse(**kwargs)


def test_bedrock_falls_back_on_account_entitlement_denial_and_remembers_it():
    from sova.providers.llm.bedrock import BedrockLLM

    now = [1000.0]
    client = _EntitlementClient(blocked={"us.anthropic.claude-haiku-5-5"})
    llm = BedrockLLM(
        region="us-west-2",
        chat_model="us.anthropic.claude-haiku-5-5",
        client=client,
        fallback_model="us.anthropic.claude-haiku-4-5-20251001-v1:0",
        fallback_cooldown_s=3600,
        clock=lambda: now[0],
    )
    resp = llm.chat([{"role": "user", "content": "hi"}])
    assert resp.text == "bedrock says hi"
    assert resp.model == "us.anthropic.claude-haiku-4-5-20251001-v1:0"  # what gets billed/costed
    assert resp.raw["fallback_from"] == "us.anthropic.claude-haiku-5-5"
    assert client.calls == [
        "us.anthropic.claude-haiku-5-5",
        "us.anthropic.claude-haiku-4-5-20251001-v1:0",
    ]

    # Within the cooldown the primary is not probed again.
    now[0] += 600
    llm.chat([{"role": "user", "content": "again"}])
    assert client.calls[-1] == "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    assert len(client.calls) == 3
    assert llm.effective_model() == "us.anthropic.claude-haiku-4-5-20251001-v1:0"

    # After the cooldown the primary is probed; once entitled it is used again.
    now[0] += 3600
    client.blocked = set()
    resp = llm.chat([{"role": "user", "content": "later"}])
    assert resp.model == "us.anthropic.claude-haiku-5-5"
    assert "fallback_from" not in resp.raw
    assert client.calls[-1] == "us.anthropic.claude-haiku-5-5"


def test_bedrock_iam_denial_is_not_retried_on_the_fallback_model():
    """An IAM denial is an operator configuration bug: surface it, never mask it."""
    from botocore.exceptions import ClientError

    from sova.providers.llm.bedrock import BedrockLLM

    class IamDenied(_FakeBedrockClient):
        calls = 0

        def converse(self, **kwargs):
            self.calls += 1
            raise ClientError(
                {
                    "Error": {
                        "Code": "AccessDeniedException",
                        "Message": "User: arn:aws:iam::1:user/x is not authorized to perform: "
                        "bedrock:InvokeModel on resource: arn:aws:bedrock:...",
                    }
                },
                "Converse",
            )

    client = IamDenied()
    llm = BedrockLLM(region="us-west-2", chat_model="a", client=client, fallback_model="b")
    with pytest.raises(ClientError):
        llm.chat([{"role": "user", "content": "hi"}])
    assert client.calls == 1
    assert llm.effective_model() == "a"


def test_bedrock_no_fallback_configured_raises_entitlement_denial():
    from botocore.exceptions import ClientError

    from sova.providers.llm.bedrock import BedrockLLM

    client = _EntitlementClient(blocked={"a"})
    llm = BedrockLLM(region="us-west-2", chat_model="a", client=client, fallback_model=None)
    with pytest.raises(ClientError):
        llm.chat([{"role": "user", "content": "hi"}])
    assert client.calls == ["a"]


# ------------------------------------------------------------- max_tokens plumbing
def test_bedrock_max_tokens_merges_into_inference_config_with_temperature():
    """`LLMProvider.chat(max_tokens=)` -> Converse `inferenceConfig.maxTokens` (2026-11-02,
    the long-term screen's output cap); temperature and maxTokens share one inferenceConfig and
    neither is sent unless a caller set it."""
    from sova.providers.llm.bedrock import BedrockLLM

    fake = _FakeBedrockClient()
    llm = BedrockLLM(region="us-east-1", chat_model="test-model", client=fake)
    msgs = [{"role": "system", "content": "be brief"}, {"role": "user", "content": "hello"}]

    llm.chat(msgs, max_tokens=900)
    assert fake.last_converse["inferenceConfig"] == {"maxTokens": 900}
    llm.chat(msgs, temperature=0.2, max_tokens=1000)
    assert fake.last_converse["inferenceConfig"] == {"temperature": 0.2, "maxTokens": 1000}
    llm.chat(msgs, temperature=0.2)
    assert fake.last_converse["inferenceConfig"] == {"temperature": 0.2}
    resp = llm.chat(msgs)
    assert "inferenceConfig" not in fake.last_converse
    # the stop reason is surfaced so a structured caller can tell a cut-off reply apart
    assert resp.raw["stopReason"] == "end_turn" and resp.truncated is False

    class CutOff(_FakeBedrockClient):
        def converse(self, **kwargs):
            out = super().converse(**kwargs)
            out["stopReason"] = "max_tokens"
            return out

    cut = BedrockLLM(region="us-east-1", chat_model="test-model", client=CutOff()).chat(
        msgs, max_tokens=5
    )
    assert cut.truncated is True


def test_ollama_max_tokens_is_num_predict_and_echo_ignores_it():
    from sova.providers.llm.echo import EchoLLM
    from sova.providers.llm.ollama import OllamaLLM

    class _Resp:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            return None

        def json(self):
            return self._data

    class _Stub:
        def __init__(self):
            self.posts = []

        def post(self, path, json=None):
            self.posts.append((path, json))
            return _Resp(
                {
                    "message": {"content": "{}"},
                    "prompt_eval_count": 3,
                    "eval_count": 2,
                    "done_reason": "length",
                }
            )

    llm = OllamaLLM(host="http://127.0.0.1:1", chat_model="m", embed_model="e")
    stub = _Stub()
    llm._client = stub  # no socket: the stub records the payload
    msgs = [{"role": "user", "content": "hi"}]
    resp = llm.chat(msgs, max_tokens=700)
    assert stub.posts[-1][1]["options"] == {"num_predict": 700}
    assert resp.truncated is True  # Ollama's done_reason == "length"
    llm.chat(msgs, temperature=0.1, max_tokens=700)
    assert stub.posts[-1][1]["options"] == {"temperature": 0.1, "num_predict": 700}
    llm.chat(msgs)
    assert "options" not in stub.posts[-1][1]
    # Echo generates nothing: the argument is accepted and ignored
    echo = EchoLLM().chat(msgs, max_tokens=5)
    assert echo.text == "ECHO: hi" and echo.truncated is False


def test_call_structured_passes_max_tokens_and_caches_the_tail_on_request():
    """`call_structured(max_tokens=, cache_tail=)`: the cap reaches the provider only when
    set (older provider doubles without the parameter keep working), and with `cache_tail`
    the schema-bearing last system block carries a cache point too (long-term screen: the same
    role skill + schema on 15 consecutive calls)."""
    from pydantic import BaseModel

    from sova.intelligence.llm_json import call_structured
    from sova.providers.llm.bedrock import BedrockLLM

    class Out(BaseModel):
        ok: bool

    class JsonClient(_FakeBedrockClient):
        def converse(self, **kwargs):
            out = super().converse(**kwargs)
            out["output"]["message"]["content"] = [{"text": '{"ok": true}'}]
            return out

    fake = JsonClient()
    llm = BedrockLLM(region="us-east-1", chat_model="us.anthropic.claude-haiku-4-5", client=fake)
    res = call_structured(llm, Out, ["base skills", "role skill"], "dossier", max_tokens=1000)
    assert res.data.ok is True and fake.last_converse["inferenceConfig"] == {"maxTokens": 1000}
    system = fake.last_converse["system"]
    assert [b for b in system if "cachePoint" in b] and "cachePoint" not in system[-1]
    call_structured(llm, Out, ["base skills", "role skill"], "dossier", cache_tail=True)
    system = fake.last_converse["system"]
    assert sum(1 for b in system if "cachePoint" in b) == 2 and "cachePoint" in system[-1]
    assert "inferenceConfig" not in fake.last_converse  # no cap requested -> none sent

    class Legacy:  # a provider double from before the parameter existed
        name = "legacy"

        def __init__(self):
            self.kwargs = None

        def chat(self, messages, model=None, temperature=None):
            self.kwargs = {"model": model}
            from sova.providers.base import LLMResponse

            return LLMResponse(text='{"ok": true}', model="legacy")

        def embed(self, texts):
            return [[0.0] for _ in texts]

    legacy = Legacy()
    assert call_structured(legacy, Out, "sys", "user").data.ok is True  # no max_tokens kwarg
