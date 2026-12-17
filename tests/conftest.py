"""Tracing is off in tests, so `make test` (which loads .env) never sends spans to
Langfuse. Tests that check tracing install an in-memory client themselves."""

from collections.abc import Iterator

import pytest

from llm import tracing


@pytest.fixture(autouse=True)
def no_tracing() -> Iterator[None]:
    tracing.init(None)
    tracing.disable()
    yield
    tracing.init(None)
    tracing.disable()
