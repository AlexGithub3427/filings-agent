"""Tests for Langfuse tracing (OBS-2): spans go to an in-memory exporter."""

from collections.abc import Iterator
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from langfuse import Langfuse
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export.in_memory_span_exporter import (
    InMemorySpanExporter,
)

from agents.baseline import RagBaseline
from evals import run
from evals.dataset import Question
from llm import tracing
from llm.client import LLMClient
from retrieval.search import BM25
from tests.test_llm_client import FakeSDK, response

CHUNK = "chunk:0000320193-24-000123:"


@pytest.fixture
def spans() -> Iterator[InMemorySpanExporter]:
    exporter = InMemorySpanExporter()
    lf = Langfuse(
        public_key=f"pk-{uuid4()}",  # the SDK shares resources per key
        secret_key="sk-test",
        base_url="http://127.0.0.1:9",  # never contacted: spans stay in memory
        span_exporter=exporter,
        tracer_provider=TracerProvider(),
    )
    tracing.init(lf)
    yield exporter
    lf.shutdown()


def by_name(exporter: InMemorySpanExporter) -> dict[str, ReadableSpan]:
    tracing.flush()
    return {s.name: s for s in exporter.get_finished_spans()}


def attr(span: ReadableSpan, key: str) -> Any:
    assert span.attributes is not None
    return span.attributes.get(key)


def baseline(tmp_path: Path) -> RagBaseline:
    chunks = [
        {
            "chunk_id": f"{CHUNK}1",
            "header": "AAPL 2024",
            "text": "net sales $391,035 million",
        },
        {"chunk_id": f"{CHUNK}2", "header": "AAPL 2024", "text": "risk factors"},
    ]
    config = {
        "retrieval": {"method": "bm25", "top_k": 1},
        "models": {"answer": "claude-sonnet-5-5"},
        "prompts": {"answer": "answer_v1"},
    }
    llm = LLMClient(cache_dir=tmp_path, sdk=FakeSDK(response("$391,035 million")))
    return RagBaseline(config, llm=llm, index=BM25(chunks))


Q = Question(
    id="dev-001",
    question="What were Apple's net sales in fiscal 2024?",
    answer_type="numeric",
    answer="$391,035 million",
    evidence=(),
    type="lookup",
    value=391035000000,
    unit="USD",
)


def test_question_trace_has_run_question_and_a_span_per_step(
    tmp_path: Path, spans: InMemorySpanExporter
) -> None:
    rows = run.run_questions(baseline(tmp_path), [Q], 1, "run-1", ["rag", "dev"])
    got = by_name(spans)
    assert set(got) == {"question", "retrieve", "llm"}
    root = got["question"]
    for s in got.values():  # every observation is in the question's trace
        assert s.context is not None and root.context is not None
        assert s.context.trace_id == root.context.trace_id
        assert attr(s, "session.id") == "run-1"
        assert attr(s, "langfuse.trace.name") == "dev-001"
        assert attr(s, "langfuse.trace.metadata.question_id") == '"dev-001"'
        assert attr(s, "langfuse.trace.tags") == ("rag", "dev")
    assert rows[0]["trace_id"] == format(root.context.trace_id, "032x")
    assert rows[0]["correct"] is True
    assert attr(got["retrieve"], "langfuse.observation.type") == "retriever"
    assert f"{CHUNK}1" in attr(got["retrieve"], "langfuse.observation.output")


def test_llm_call_is_a_generation_with_usage_and_actual_spend(
    tmp_path: Path, spans: InMemorySpanExporter
) -> None:
    LLMClient(cache_dir=tmp_path, sdk=FakeSDK(response())).complete(
        "claude-sonnet-5-5", "system", "question"
    )
    LLMClient(cache_dir=tmp_path, sdk=FakeSDK()).complete(  # cache hit
        "claude-sonnet-5-5", "system", "question"
    )
    tracing.flush()
    first, hit = spans.get_finished_spans()
    assert attr(first, "langfuse.observation.type") == "generation"
    assert attr(first, "langfuse.observation.model.name") == "claude-sonnet-5-5"
    assert '"input": 8000' in attr(first, "langfuse.observation.usage_details")
    assert attr(first, "langfuse.observation.cost_details") == '{"total": 0.018}'
    assert attr(hit, "langfuse.observation.cost_details") == '{"total": 0.0}'
    assert attr(hit, "langfuse.observation.metadata.cached") == "true"


def test_no_keys_means_no_tracing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    tracing.init(None)  # enabled, but no keys: every call is a no-op
    assert tracing.client() is None
    rows = run.run_questions(baseline(tmp_path), [Q], 1, "run-1")
    assert rows[0]["trace_id"] is None and rows[0]["correct"] is True


def test_disable_stops_tracing(spans: InMemorySpanExporter) -> None:
    tracing.disable()
    with (
        tracing.question_trace("run-1", "test-001", 0, []) as trace,
        tracing.observe("retrieve"),
    ):
        pass
    assert trace.trace_id is None and by_name(spans) == {}
