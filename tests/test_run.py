"""Tests for the eval runner (EVL-2)."""

import json
from dataclasses import replace
from pathlib import Path

import pytest

from agents.system import SystemAnswer
from evals import run
from evals.dataset import Evidence, Question, load

ROOT = Path(__file__).parent.parent
DEV = ROOT / "evals" / "datasets" / "dev.jsonl"


def q(qid: str, answer_type: str, type_: str, hard: tuple[str, ...] = ()) -> Question:
    numeric = answer_type == "numeric"
    return Question(
        id=qid,
        question=f"question {qid}",
        answer_type=answer_type,
        answer="$13.64" if numeric else "gold",
        evidence=(),
        type=type_,
        hard=hard,
        value=13.64 if numeric else None,
        unit="USD/share" if numeric else None,
    )


NUM = q("n1", "numeric", "lookup", ("confusable-metric",))
ABS = q("a1", "abstain", "unanswerable")
TXT = q("t1", "text", "text")


@pytest.mark.parametrize(
    ("question", "text", "abstained", "expected"),
    [
        (NUM, "Diluted EPS was $13.64.", False, True),
        (NUM, "Diluted EPS was $13.70.", False, True),  # within 1% (D-EVL-9 limit)
        (NUM, "Diluted EPS was $12.00.", False, False),
        (NUM, "Not in the filings.", True, False),
        (ABS, "Not in the filings.", True, True),
        (ABS, "It was $5 billion.", False, False),
        (TXT, "Some explanation.", False, None),
        (TXT, "Not in the filings.", True, False),
    ],
)
def test_grade(
    question: Question, text: str, abstained: bool, expected: bool | None
) -> None:
    assert run.grade(question, text, abstained) is expected


def row(qid: str, correct: bool | None, abstained: bool = False, **kw: object) -> dict:
    base = {
        "id": qid,
        "repeat": 0,
        "correct": correct,
        "abstained": abstained,
        "cost_usd": 0.01,
        "latency_s": 1.0,
        "error": None,
    }
    return {**base, **kw}


def test_metrics_leave_ungraded_text_out_of_accuracy() -> None:
    rows = [row("n1", True), row("a1", False), row("t1", None)]
    m = run.metrics(rows, [NUM, ABS, TXT])
    assert (m["n"], m["graded"], m["accuracy"]) == (3, 2, 0.5)
    assert m["numeric_within_1pct"] == 1.0
    assert m["abstention_recall"] == 0.0
    assert m["false_abstention_rate"] == 0.0
    assert m["cost_usd"] == 0.03
    assert m["by_tag"]["confusable-metric"] == {"n": 1, "graded": 1, "accuracy": 1.0}
    assert m["by_tag"]["text"] == {"n": 1, "graded": 0, "accuracy": None}


def test_retrieval_metrics_by_evidence_kind() -> None:
    def with_gold(qid: str, *ids: str) -> Question:
        evidence = tuple(Evidence(id=i) for i in ids)
        return replace(q(qid, "numeric", "lookup"), evidence=evidence)

    questions = [
        with_gold("g1", "chunk:c1", "xbrl:x1"),
        with_gold("g2", "chunk:c2"),
        ABS,  # no gold: left out
    ]
    rows = [
        row("g1", True, retrieved_ids=["chunk:c:9", "chunk:c1"]),
        row("g2", True, retrieved_ids=["chunk:c:9"]),
        row("a1", True, abstained=True, retrieved_ids=[]),
    ]
    m = run.metrics(rows, questions)["retrieval"]
    assert m["all"] == {
        "n": 2,
        "recall_at_10": 0.25,
        "answer_bearing_recall_at_10": 0.25,  # no texts: same as recall
        "mrr": 0.25,
    }
    assert m["chunk"]["recall_at_10"] == 0.5 and m["chunk"]["mrr"] == 0.25
    assert m["xbrl"] == {
        "n": 1,
        "recall_at_10": 0.0,
        "answer_bearing_recall_at_10": 0.0,
        "mrr": 0.0,
    }


def test_answer_bearing_recall_counts_chunks_that_hold_gold() -> None:
    gold = (
        Evidence("chunk:c:1", quote="Total net sales"),
        Evidence("xbrl:AAPL:Revenues:2024", value=391035e6),
    )
    question = replace(q("g1", "numeric", "lookup"), evidence=gold)
    table = "Total net sales 391,035 383,285"  # holds both items, but isn't gold
    rows = [row("g1", True, retrieved_ids=["chunk:c:9"])]
    m = run.metrics(rows, [question], {"chunk:c:9": table})["retrieval"]
    assert m["all"]["recall_at_10"] == 0.0
    assert m["all"]["answer_bearing_recall_at_10"] == 1.0
    assert m["xbrl"]["answer_bearing_recall_at_10"] == 1.0

    other_filing = [row("g1", True, retrieved_ids=["chunk:d:9"])]
    m = run.metrics(other_filing, [question], {"chunk:d:9": table})["retrieval"]
    assert m["chunk"]["answer_bearing_recall_at_10"] == 0.0  # quote: own filing only
    assert m["xbrl"]["answer_bearing_recall_at_10"] == 1.0  # value: any filing


def test_metrics_per_repeat_and_latency_percentiles() -> None:
    rows = [
        row("n1", True, latency_s=1.0),
        row("n1", False, repeat=1, latency_s=3.0),
        row("a1", True, abstained=True, latency_s=2.0),
        row("a1", True, abstained=True, repeat=1, latency_s=10.0),
    ]
    m = run.metrics(rows, [NUM, ABS])
    assert m["accuracy_by_repeat"] == [1.0, 0.5]
    assert (m["latency_p50_s"], m["latency_p95_s"]) == (2.0, 10.0)
    assert m["abstention_recall"] == 1.0


class Flaky:
    def answer(self, question: str) -> SystemAnswer:
        if question.endswith("n1"):
            raise TimeoutError("model timed out")
        return SystemAnswer("Not in the filings.", abstained=True, cost_usd=0.5)


def test_run_questions_records_errors_as_wrong_and_continues() -> None:
    rows = run.run_questions(Flaky(), [NUM, ABS], repeats=2)
    assert [(r["id"], r["repeat"]) for r in rows] == [
        ("n1", 0),
        ("a1", 0),
        ("n1", 1),
        ("a1", 1),
    ]
    assert rows[0]["correct"] is False and "TimeoutError" in rows[0]["error"]
    assert rows[1]["correct"] is True and rows[1]["cost_usd"] == 0.5
    assert "question" not in rows[0]  # held-out text never lands in results


def test_load_config_checks_name_and_system(tmp_path: Path) -> None:
    assert run.load_config(ROOT / "configs" / "abstain.yaml")["system"] == "abstain"
    bad = tmp_path / "bad.yaml"
    bad.write_text("name: x\nsystem: nope\n")
    with pytest.raises(ValueError, match="system must be one of"):
        run.load_config(bad)
    bad.write_text("system: abstain\n")
    with pytest.raises(ValueError, match="needs a name"):
        run.load_config(bad)


def test_test_split_needs_heldout_dir(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("HELDOUT_DIR", raising=False)
    with pytest.raises(SystemExit, match="HELDOUT_DIR"):
        run.dataset_path("test")
    assert run.dataset_path("dev") == run.DEV_PATH


def test_index_record_recomputes_id_and_checks_manifest(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    from retrieval.index_id import build_id, chunk_set_hash, index_spec

    bm25 = {"retrieval": {"method": "bm25"}}
    dense = {"retrieval": {"method": "dense"}, "models": {"embed": "voyage-finance-2"}}
    assert run.index_record(bm25, tmp_path) == (None, None)  # no chunks
    (tmp_path / "chunks").mkdir()
    (tmp_path / "chunks" / "a.jsonl").write_text("one\n")
    assert run.index_record({"system": "abstain"}, tmp_path) == (None, None)

    bid, index = run.index_record(dense, tmp_path)
    chunks = chunk_set_hash(tmp_path)
    assert chunks is not None
    assert bid == build_id(index_spec(chunks, "dense", "voyage-finance-2"))
    assert index is not None and index["in_manifest"] is False
    assert "not in the manifest" in capsys.readouterr().out

    (tmp_path / "index").mkdir()
    (tmp_path / "index" / "manifest.json").write_text(json.dumps({bid: {}}))
    assert run.index_record(dense, tmp_path)[1] == {
        **index_spec(chunks, "dense", "voyage-finance-2"),
        "in_manifest": True,
    }
    assert run.index_record(bm25, tmp_path)[0] != bid  # each method has its own ID


def test_prompt_files_hash_each_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(run, "PROMPTS_DIR", tmp_path)
    (tmp_path / "answer_v1.md").write_text("Answer with citations.")
    out = run.prompt_files({"answer": "answer_v1"})
    assert out["answer"]["file"].endswith("answer_v1.md")
    assert len(out["answer"]["sha256"]) == 12
    with pytest.raises(FileNotFoundError):
        run.prompt_files({"answer": "answer_v9"})


def test_main_writes_run_metadata_and_answers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(ROOT)
    monkeypatch.setattr(run, "RESULTS_DIR", tmp_path)
    monkeypatch.setenv("DATA_DIR", str(tmp_path / "no-data"))
    assert run.main(["--split", "dev", "--config", "configs/abstain.yaml"]) == 0

    (out,) = (tmp_path / "dev").iterdir()
    meta = json.loads((out / "run.json").read_text())
    questions = load(DEV)
    assert len(meta["commit"]) == 40 and isinstance(meta["dirty"], bool)
    assert out.name == meta["run_id"] and meta["run_id"].endswith(meta["commit"][:7])
    assert meta["index_id"] is None and meta["index"] is None  # retrieves nothing
    assert (meta["system"], meta["models"], meta["prompts"]) == ("abstain", {}, {})
    assert meta["n_questions"] == len(questions)

    answers = [json.loads(line) for line in (out / "answers.jsonl").open()]
    assert len(answers) == len(questions)
    m = meta["metrics"]
    n_abstain = sum(x.answer_type == "abstain" for x in questions)
    assert m["abstention_recall"] == 1.0 and m["false_abstention_rate"] == 1.0
    assert m["accuracy"] == round(n_abstain / m["graded"], 4)
    assert answers[0]["retrieved_ids"] == []
    assert m["retrieval"]["all"]["recall_at_10"] == 0.0  # the floor retrieves nothing


def test_fatal_llm_errors_stop_the_run() -> None:
    from llm.client import SpendCapExceeded

    class Broke:
        def answer(self, question: str) -> SystemAnswer:
            raise SpendCapExceeded("spent $5.00 of $5.00")

    with pytest.raises(SpendCapExceeded):
        run.run_questions(Broke(), [NUM, ABS], repeats=1)
