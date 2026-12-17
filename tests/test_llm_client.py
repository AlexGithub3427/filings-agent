"""Tests for the LLM client (OBS-1), with a fake SDK: no network calls."""

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from llm.client import (
    FALLBACK_BETA,
    FatalLLMError,
    IncompleteResponse,
    LLMClient,
    SpendCapExceeded,
    cost_usd,
)


def response(
    text: str = "$13.64 [chunk:x]", stop: str = "end_turn", **usage: int
) -> Any:
    u = {"input_tokens": 8000, "output_tokens": 200}
    u |= {"cache_read_input_tokens": 0, "cache_creation_input_tokens": 0} | usage
    return SimpleNamespace(
        content=[
            SimpleNamespace(type="thinking", thinking=""),
            SimpleNamespace(type="text", text=text),
        ],
        model="claude-sonnet-5-5",
        stop_reason=stop,
        usage=SimpleNamespace(**u),
    )


class FakeSDK:
    def __init__(self, *responses: Any) -> None:
        self.responses = list(responses)
        self.calls: list[dict[str, Any]] = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self.create))

    def create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        return self.responses.pop(0)


def client(tmp_path: Path, sdk: FakeSDK, cap: float = 5.0) -> LLMClient:
    return LLMClient(cache_dir=tmp_path, max_spend_usd=cap, sdk=sdk)


def test_cost_uses_per_model_prices() -> None:
    # Sonnet 5.5: $2 in, $10 out, $2.50 cache write, $0.10 cache read per MTok
    assert cost_usd("claude-sonnet-5-5", 8000, 200, 0, 0) == pytest.approx(0.018)
    assert cost_usd("claude-sonnet-5-5", 0, 0, 1000, 10000) == pytest.approx(0.0035)
    with pytest.raises(KeyError, match="no price"):
        cost_usd("claude-unknown", 1, 1, 0, 0)


def test_complete_returns_text_and_cost_and_sends_fallback(tmp_path: Path) -> None:
    sdk = FakeSDK(response())
    llm = client(tmp_path, sdk)
    c = llm.complete("claude-sonnet-5-5", "system", "question", effort="low")
    assert (c.text, c.cached, c.cost_usd) == ("$13.64 [chunk:x]", False, 0.018)
    assert llm.spent_usd == pytest.approx(0.018)
    call = sdk.calls[0]
    assert call["betas"] == [FALLBACK_BETA] and call["fallbacks"] == "default"
    assert call["output_config"] == {"effort": "low"}
    assert call["messages"] == [{"role": "user", "content": "question"}]


def test_cache_hit_skips_sdk_keeps_cost_and_spends_nothing(tmp_path: Path) -> None:
    llm = client(tmp_path, FakeSDK(response()))
    first = llm.complete("claude-sonnet-5-5", "system", "question")
    again = client(tmp_path, FakeSDK())  # no responses: any SDK call would fail
    hit = again.complete("claude-sonnet-5-5", "system", "question")
    assert hit.cached and hit.text == first.text and hit.cost_usd == first.cost_usd
    assert again.spent_usd == 0.0


def test_spend_cap_stops_new_calls(tmp_path: Path) -> None:
    llm = client(tmp_path, FakeSDK(response(), response()), cap=0.01)
    llm.complete("claude-sonnet-5-5", "system", "q1")  # $0.018 spent: over the cap
    with pytest.raises(SpendCapExceeded):
        llm.complete("claude-sonnet-5-5", "system", "q2")


def test_incomplete_response_raises_and_is_not_cached(tmp_path: Path) -> None:
    sdk = FakeSDK(response(stop="refusal"), response())
    llm = client(tmp_path, sdk)
    with pytest.raises(IncompleteResponse, match="refusal"):
        llm.complete("claude-sonnet-5-5", "system", "question")
    assert llm.spent_usd > 0  # a refused call is still billed
    assert not llm.complete("claude-sonnet-5-5", "system", "question").cached
    assert len(sdk.calls) == 2


def test_missing_credentials_is_fatal(tmp_path: Path) -> None:
    class NoCredentials(FakeSDK):
        def create(self, **kwargs: Any) -> Any:
            raise TypeError("Could not resolve authentication method. Expected ...")

    with pytest.raises(FatalLLMError, match="no Anthropic credentials"):
        client(tmp_path, NoCredentials()).complete("claude-sonnet-5-5", "s", "q")


def test_output_schema_sends_json_schema_format(tmp_path: Path) -> None:
    from agents.schemas import Answer

    sdk = FakeSDK(response(), response())
    llm = client(tmp_path, sdk)
    llm.complete("claude-sonnet-5-5", "s", "q", "low", output_schema=Answer)
    fmt = sdk.calls[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert fmt["schema"]["required"] == ["answer", "claims", "abstained"]
    assert fmt["schema"]["additionalProperties"] is False
    # the schema is part of the cache key: the same prompt without it is a miss
    assert not llm.complete("claude-sonnet-5-5", "s", "q", "low").cached
    assert "format" not in sdk.calls[1]["output_config"]


class FakeVoyage:
    """Embeds each text as [len(text), 1.0] and bills 10 tokens per text."""

    def __init__(self) -> None:
        self.calls: list[tuple[list[str], dict[str, Any]]] = []

    def embed(self, texts: list[str], **kwargs: Any) -> Any:
        self.calls.append((texts, kwargs))
        return SimpleNamespace(
            embeddings=[[float(len(t)), 1.0] for t in texts],
            total_tokens=10 * len(texts),
        )


def test_embed_batches_and_bills_only_uncached_texts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("llm.client.EMBED_BATCH", 2)
    voyage = FakeVoyage()
    llm = LLMClient(cache_dir=tmp_path, embed_sdk=voyage)
    e = llm.embed("voyage-finance-2", ["a", "bb", "ccc"], "document")
    assert e.vectors == [[1.0, 1.0], [2.0, 1.0], [3.0, 1.0]]
    assert e.tokens == 30 and e.cost_usd == pytest.approx(30 * 0.12 / 1e6)
    assert [texts for texts, _ in voyage.calls] == [["a", "bb"], ["ccc"]]
    kwargs = voyage.calls[0][1]
    assert kwargs["model"] == "voyage-finance-2" and kwargs["truncation"] is False
    assert kwargs["input_type"] == "document"

    # a new client on the same cache sends only the new text, keeping order
    again = LLMClient(cache_dir=tmp_path, embed_sdk=(v2 := FakeVoyage()))
    e2 = again.embed("voyage-finance-2", ["dddd", "a", "bb"], "document")
    assert e2.vectors == [[4.0, 1.0], [1.0, 1.0], [2.0, 1.0]]
    assert [texts for texts, _ in v2.calls] == [["dddd"]] and e2.tokens == 10
    # input type is part of the key: the same text as a query is a miss
    again.embed("voyage-finance-2", ["a"], "query")
    assert v2.calls[-1][0] == ["a"]


def test_embed_needs_a_key_and_a_price(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("VOYAGE_API_KEY", raising=False)
    with pytest.raises(FatalLLMError, match="VOYAGE_API_KEY"):
        LLMClient(cache_dir=tmp_path).embed("voyage-finance-2", ["a"], "query")
    with pytest.raises(KeyError, match="no price"):
        LLMClient(cache_dir=tmp_path).embed("voyage-unknown", ["a"], "query")


def test_embed_respects_spend_cap(tmp_path: Path) -> None:
    llm = LLMClient(cache_dir=tmp_path, max_spend_usd=1e-9, embed_sdk=FakeVoyage())
    llm.embed("voyage-finance-2", ["a"], "query")  # spends past the tiny cap
    with pytest.raises(SpendCapExceeded):
        llm.embed("voyage-finance-2", ["b"], "query")
