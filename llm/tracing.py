"""Langfuse tracing (OBS-2): one trace per question, one observation per step.

- ``question_trace`` opens a question's root span. The eval run ID is the trace's
  session (all questions of a run are grouped), the question ID is the trace's
  name, and both go in its metadata. It yields the trace ID for the answer row.
- ``observe`` opens a child observation for a step: retrieval, an LLM call
  (``as_type="generation"``, recorded by ``llm.client``), and later each tool call.

Tracing is on when ``LANGFUSE_PUBLIC_KEY`` and ``LANGFUSE_SECRET_KEY`` are set, and
everything here is a no-op otherwise. ``disable()`` turns it off for the process:
the runner calls it for the held-out split, so held-out questions never reach
Langfuse (from where failure analysis could read them).
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from langfuse import Langfuse, propagate_attributes

_client: Langfuse | None = None
_disabled = False


class _NoOp:
    trace_id: str | None = None

    def update(self, **fields: Any) -> None:
        pass

    def score_trace(self, **fields: Any) -> None:
        pass


_NOOP = _NoOp()


def init(client: Langfuse | None) -> None:
    """Use this client (tests pass one with an in-memory exporter); None resets."""
    global _client, _disabled
    _client, _disabled = client, False


def disable() -> None:
    global _disabled
    _disabled = True


def client() -> Langfuse | None:
    global _client
    if _disabled:
        return None
    if (
        _client is None
        and os.environ.get("LANGFUSE_PUBLIC_KEY")
        and (os.environ.get("LANGFUSE_SECRET_KEY"))
    ):
        _client = Langfuse()  # reads keys and LANGFUSE_BASE_URL from the env
    return _client


@contextmanager
def observe(name: str, as_type: str = "span", **fields: Any) -> Iterator[Any]:
    """A child observation of the current one; ``fields`` are Langfuse's
    (input, metadata, model, ...). Yields an object with ``update(**fields)``."""
    lf = client()
    if lf is None:
        yield _NOOP
        return
    with lf.start_as_current_observation(name=name, as_type=as_type, **fields) as obs:  # type: ignore[call-overload]
        yield obs


@contextmanager
def question_trace(
    run_id: str, question_id: str, repeat: int, tags: list[str]
) -> Iterator[Any]:
    """Root span for one question of an eval run. Yields an object with
    ``trace_id`` (None when tracing is off), ``update`` and ``score_trace``."""
    lf = client()
    if lf is None:
        yield _NOOP
        return
    meta = {"run_id": run_id, "question_id": question_id, "repeat": str(repeat)}
    with (
        lf.start_as_current_observation(name="question") as root,
        propagate_attributes(
            session_id=run_id, trace_name=question_id, tags=tags, metadata=meta
        ),
    ):
        yield root


def flush() -> None:
    if _client is not None and not _disabled:
        _client.flush()
