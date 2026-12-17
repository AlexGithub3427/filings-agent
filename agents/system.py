"""The interface the eval runner calls, and a stub system that always abstains.

A system is built from its config (``configs/*.yaml``) and answers one question at
a time. AGT-1 and later agents implement ``System`` and register in
``evals.run.SYSTEMS``.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol

ABSTAIN_TEXT = "Not in the filings."


@dataclass(frozen=True)
class SystemAnswer:
    text: str
    abstained: bool = False
    evidence_ids: list[str] = field(default_factory=list)
    cost_usd: float = 0.0
    # Every evidence ID the system retrieved, best first; scored by EVL-4.
    retrieved_ids: list[str] = field(default_factory=list)


class System(Protocol):
    def answer(self, question: str) -> SystemAnswer: ...


class AlwaysAbstain:
    """No-LLM floor: abstains on every question. Exercises the runner end to end."""

    def __init__(self, config: dict[str, Any]) -> None:
        pass

    def answer(self, question: str) -> SystemAnswer:
        return SystemAnswer(ABSTAIN_TEXT, abstained=True)
