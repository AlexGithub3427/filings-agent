"""Tests for the AGT-2 typed schemas and the one-repair-retry parser: no network."""

import json
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

from agents.schemas import Answer, Claim, Evidence, Verdict, parse_with_repair
from llm.client import Completion

CHUNK = "chunk:0000950170-25-100235:63"


def answer(**overrides: Any) -> dict[str, Any]:
    a: dict[str, Any] = {
        "answer": "$106.3 billion",
        "claims": [{"text": "Intelligent Cloud revenue", "evidence_ids": [CHUNK]}],
        "abstained": False,
    }
    return a | overrides


@pytest.mark.parametrize(
    "eid",
    [
        CHUNK,
        "table:aapl-2024-income:3",
        "xbrl:AAPL:RevenueFromContractWithCustomerExcludingAssessedTax:2024",
        "xbrl:BRK.B:EarningsPerShareDiluted:2023",
    ],
)
def test_evidence_id_formats_accepted(eid: str) -> None:
    assert Evidence(id=eid, source="s", text="t").id == eid


@pytest.mark.parametrize(
    "eid", ["chunk:x", "chunk:0000950170-25-100235", "xbrl:AAPL:Rev:24", "doc:1", ""]
)
def test_malformed_evidence_ids_rejected(eid: str) -> None:
    with pytest.raises(ValidationError):
        Claim(text="t", evidence_ids=[eid])


def test_claim_needs_evidence() -> None:
    with pytest.raises(ValidationError):
        Claim(text="t", evidence_ids=[])


def test_answer_cite_or_abstain() -> None:
    assert Answer.model_validate(answer()).evidence_ids == [CHUNK]
    abstain = answer(answer="Not in the filings.", claims=[], abstained=True)
    assert Answer.model_validate(abstain).evidence_ids == []
    with pytest.raises(ValidationError, match="at least one claim"):
        Answer.model_validate(answer(claims=[]))
    with pytest.raises(ValidationError, match="no claims"):
        Answer.model_validate(answer(abstained=True))
    with pytest.raises(ValidationError, match="extra"):
        Answer.model_validate(answer(confidence=0.9))


def test_answer_evidence_ids_unique_in_order() -> None:
    other = "chunk:0000950170-25-100235:64"
    a = Answer.model_validate(
        answer(
            claims=[
                {"text": "a", "evidence_ids": [other, CHUNK]},
                {"text": "b", "evidence_ids": [CHUNK]},
            ]
        )
    )
    assert a.evidence_ids == [other, CHUNK]


def test_answer_rejects_ids_not_provided() -> None:
    ok = {"allowed_ids": {CHUNK}}
    assert Answer.model_validate(answer(), context=ok)
    with pytest.raises(ValidationError, match="not provided"):
        Answer.model_validate(answer(), context={"allowed_ids": set()})


def test_verdict_supported_iff_no_issues() -> None:
    assert Verdict(supported=True, issues=[]).supported
    Verdict.model_validate(
        {"supported": False, "issues": [{"claim_index": 0, "problem": "wrong year"}]}
    )
    with pytest.raises(ValidationError):
        Verdict(supported=False, issues=[])
    with pytest.raises(ValidationError):
        Verdict.model_validate(
            {"supported": True, "issues": [{"claim_index": 0, "problem": "x"}]}
        )


class ScriptedLLM:
    def __init__(self, *texts: str) -> None:
        self.texts = list(texts)
        self.calls: list[dict[str, Any]] = []

    def complete(
        self,
        model: str,
        system: str,
        user: str,
        effort: str = "medium",
        output_schema: type[BaseModel] | None = None,
    ) -> Completion:
        self.calls.append({"user": user, "schema": output_schema, "effort": effort})
        return Completion(self.texts.pop(0), model, "end_turn", 10, 10, 0, 0, 0.01)


def test_parse_valid_output_makes_one_call() -> None:
    llm = ScriptedLLM(json.dumps(answer()))
    a, cost = parse_with_repair(llm, "m", "sys", "q", Answer, "low")
    assert a.answer == "$106.3 billion" and cost == 0.01
    assert llm.calls == [{"user": "q", "schema": Answer, "effort": "low"}]


def test_parse_repairs_once_with_the_error_shown() -> None:
    bad = json.dumps(answer(claims=[{"text": "x", "evidence_ids": ["chunk:9"]}]))
    llm = ScriptedLLM(bad, json.dumps(answer()))
    a, cost = parse_with_repair(
        llm, "m", "sys", "q", Answer, context={"allowed_ids": {CHUNK}}
    )
    assert a.evidence_ids == [CHUNK] and cost == pytest.approx(0.02)
    repair = llm.calls[1]["user"]
    assert repair.startswith("q\n\n") and bad in repair
    assert "claims.0.evidence_ids.0" in repair


def test_parse_raises_after_second_failure() -> None:
    llm = ScriptedLLM("not json", json.dumps(answer(claims=[])))
    with pytest.raises(ValidationError, match="at least one claim"):
        parse_with_repair(llm, "m", "sys", "q", Answer)
    assert len(llm.calls) == 2
