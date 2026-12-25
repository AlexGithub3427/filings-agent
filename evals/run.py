"""Eval runner (EVL-2): run one system config on a dataset split and record the run.

    python -m evals.run --split dev --config configs/baseline.yaml [--repeats N]

Each run writes ``evals/results/{split}/{run_id}/``:

- ``run.json``: commit SHA and dirty flag, index build ID and spec (ING-6), the config, models, prompt
  files with their hashes, dataset hash, and metrics overall and by tag.
- ``answers.jsonl``: one graded row per question per repeat. Rows carry question
  IDs only, never question text, so held-out questions never enter the repo.
  Each row has the question's Langfuse ``trace_id`` (OBS-2; null when tracing is
  off, and always on the held-out split).

Grading: numeric answers use the numeric grader (EVL-3); abstain questions are
correct when the system abstains. Text answers stay ungraded (``correct: null``)
until the LLM judge (EVL-7) exists, and are left out of accuracy.

Retrieval (EVL-4): each row records the system's ranked ``retrieved_ids``, scored
against the question's unique gold IDs as recall@10 and MRR, over all gold and
per evidence kind (chunk, xbrl, ...). Questions without gold evidence are left out.
Answer-bearing recall@10 also counts a gold item as found when a top-10 chunk's
text holds its quote (from the same filing) or writes its value (D-EVL-16).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from agents.baseline import RagBaseline
from agents.system import AlwaysAbstain, System, SystemAnswer
from evals.dataset import Evidence, Question, load
from evals.graders import bears, grade_numeric, recall_at_k, reciprocal_rank
from llm import tracing
from llm.client import FatalLLMError
from retrieval.index_id import build_id, chunk_set_hash, index_spec, load_manifest
from retrieval.search import load_chunks

SYSTEMS: dict[str, Callable[[dict[str, Any]], System]] = {
    "abstain": AlwaysAbstain,
    "rag": RagBaseline,
}
DEV_PATH = Path("evals/datasets/dev.jsonl")
PROMPTS_DIR = Path("llm/prompts")
RESULTS_DIR = Path("evals/results")


def dataset_path(split: str) -> Path:
    if split == "dev":
        return DEV_PATH
    heldout = os.environ.get("HELDOUT_DIR")
    if not heldout:
        raise SystemExit("HELDOUT_DIR is not set")
    return Path(heldout) / f"{split}.jsonl"


def load_config(path: Path) -> dict[str, Any]:
    config = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(config, dict) or not config.get("name"):
        raise ValueError(f"{path}: config needs a name")
    if config.get("system") not in SYSTEMS:
        raise ValueError(f"{path}: system must be one of {sorted(SYSTEMS)}")
    return config


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


def git_state() -> tuple[str, bool]:
    """HEAD's SHA, and whether the tree has changes outside ``evals/results``."""

    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args], capture_output=True, text=True, check=True
        ).stdout.strip()

    dirty = git("status", "--porcelain", "--", ".", ":!evals/results")
    return git("rev-parse", "HEAD"), bool(dirty)


def index_record(
    config: dict[str, Any], data_dir: Path
) -> tuple[str | None, dict[str, Any] | None]:
    """The config's index build ID (ING-6) and its spec, or (None, None) when the
    system retrieves nothing or there are no chunks. Recomputed from the chunks and
    config, then checked against ``make index``'s manifest: a miss only warns."""
    method = (config.get("retrieval") or {}).get("method")
    chunks = chunk_set_hash(data_dir)
    if method is None or chunks is None:
        return None, None
    spec = index_spec(chunks, method, (config.get("models") or {}).get("embed"))
    bid = build_id(spec)
    in_manifest = bid in load_manifest(data_dir)
    if not in_manifest:
        print(f"warning: index {bid} is not in the manifest; run `make index`")
    return bid, {**spec, "in_manifest": in_manifest}


def prompt_files(prompts: dict[str, str]) -> dict[str, dict[str, str]]:
    """``{role: "answer_v1"}`` to each prompt's file and content hash."""
    out = {}
    for role, version in prompts.items():
        path = PROMPTS_DIR / f"{version}.md"
        out[role] = {"file": path.as_posix(), "sha256": sha256(path.read_bytes())}
    return out


def grade(q: Question, text: str, abstained: bool) -> bool | None:
    if q.answer_type == "abstain":
        return abstained
    if abstained:
        return False
    if q.answer_type == "numeric":
        assert q.value is not None and q.unit is not None
        return grade_numeric(text, q.value, q.unit, q.accept).correct
    return None  # text: needs the LLM judge (EVL-7)


def run_questions(
    system: System,
    questions: list[Question],
    repeats: int,
    run_id: str = "",
    tags: list[str] | None = None,
) -> list[dict[str, Any]]:
    rows = []
    for repeat in range(repeats):
        for q in questions:
            with tracing.question_trace(run_id, q.id, repeat, tags or []) as trace:
                start = time.perf_counter()
                error = None
                try:
                    a = system.answer(q.question)
                except FatalLLMError:
                    raise
                except Exception as err:  # noqa: BLE001  one failure must not end the run
                    a, error = SystemAnswer(""), repr(err)
                latency = round(time.perf_counter() - start, 3)
                correct = False if error else grade(q, a.text, a.abstained)
                trace.update(
                    input=q.question,
                    output=a.text,
                    level="ERROR" if error else None,
                    status_message=error,
                    metadata={"abstained": a.abstained, "evidence_ids": a.evidence_ids},
                )
                if correct is not None:
                    trace.score_trace(
                        name="correct", value=float(correct), data_type="BOOLEAN"
                    )
            rows.append(
                {
                    "id": q.id,
                    "repeat": repeat,
                    "answer": a.text,
                    "abstained": a.abstained,
                    "evidence_ids": a.evidence_ids,
                    "retrieved_ids": a.retrieved_ids,
                    "correct": correct,
                    "cost_usd": a.cost_usd,
                    "latency_s": latency,
                    "error": error,
                    "trace_id": trace.trace_id,
                }
            )
    return rows


def _rate(hits: int, n: int) -> float | None:
    return round(hits / n, 4) if n else None


def _percentile(values: list[float], p: float) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    return ordered[max(math.ceil(p * len(ordered)) - 1, 0)]


def _accuracy(rows: list[dict[str, Any]]) -> dict[str, Any]:
    graded = [r["correct"] for r in rows if r["correct"] is not None]
    return {
        "n": len(rows),
        "graded": len(graded),
        "accuracy": _rate(sum(graded), len(graded)),
    }


def _same_filing(retrieved_id: str, e: Evidence) -> bool:
    """A quote counts only in its own filing; a value may come from any filing."""
    return e.quote is None or retrieved_id.rpartition(":")[0] == e.id.rpartition(":")[0]


def retrieval_metrics(
    rows: list[dict[str, Any]],
    questions: list[Question],
    texts: dict[str, str],
    k: int = 10,
) -> dict[str, dict[str, Any]]:
    """Mean recall@k, answer-bearing recall@k and MRR, overall and per evidence kind.

    ``texts`` maps retrieved IDs to their text, for answer-bearing recall.
    """
    gold = {q.id: q.evidence for q in questions}
    kinds = sorted({e.id.split(":")[0] for q in questions for e in q.evidence})
    out = {}
    for kind in ["all", *kinds]:
        scored = []
        for r in rows:
            items = [
                e for e in gold[r["id"]] if kind == "all" or e.id.startswith(f"{kind}:")
            ]
            g = {e.id for e in items}
            if not g:
                continue
            ranked = r["retrieved_ids"]
            top = set(ranked[:k])
            found = {
                e.id
                for e in items
                for i in top & texts.keys()
                if _same_filing(i, e) and bears(texts[i], e)
            }
            scored.append(
                (
                    recall_at_k(ranked, g, k),
                    len(g & (top | found)) / len(g),
                    reciprocal_rank(ranked, g),
                )
            )
        n = len(scored)
        means = [round(sum(c) / n, 4) for c in zip(*scored)] if n else [None] * 3
        out[kind] = {
            "n": n,
            f"recall_at_{k}": means[0],
            f"answer_bearing_recall_at_{k}": means[1],
            "mrr": means[2],
        }
    return out


def metrics(
    rows: list[dict[str, Any]],
    questions: list[Question],
    texts: dict[str, str] | None = None,
) -> dict[str, Any]:
    by_id = {q.id: q for q in questions}
    numeric = [r for r in rows if by_id[r["id"]].answer_type == "numeric"]
    abstain = [r for r in rows if by_id[r["id"]].answer_type == "abstain"]
    answerable = [r for r in rows if by_id[r["id"]].answer_type != "abstain"]
    tags = sorted({t for q in questions for t in (q.type, *q.hard)})
    repeats = sorted({r["repeat"] for r in rows})
    cost = sum(r["cost_usd"] for r in rows)
    latencies = [r["latency_s"] for r in rows]
    return {
        **_accuracy(rows),
        "accuracy_by_repeat": [
            _accuracy([r for r in rows if r["repeat"] == k])["accuracy"]
            for k in repeats
        ],
        "numeric_within_1pct": _rate(sum(r["correct"] for r in numeric), len(numeric)),
        "abstention_recall": _rate(sum(r["abstained"] for r in abstain), len(abstain)),
        "false_abstention_rate": _rate(
            sum(r["abstained"] for r in answerable), len(answerable)
        ),
        "errors": sum(r["error"] is not None for r in rows),
        "cost_usd": round(cost, 6),
        "cost_per_query_usd": round(cost / len(rows), 6) if rows else None,
        "latency_p50_s": _percentile(latencies, 0.5),
        "latency_p95_s": _percentile(latencies, 0.95),
        "retrieval": retrieval_metrics(rows, questions, texts or {}),
        "by_tag": {
            t: _accuracy(
                [r for r in rows if t in (by_id[r["id"]].type, *by_id[r["id"]].hard)]
            )
            for t in tags
        },
    }


def summary(run: dict[str, Any]) -> str:
    m = run["metrics"]
    lines = [
        f"run {run['run_id']}  ({run['n_questions']} questions x {run['repeats']})",
        f"  accuracy {m['accuracy']}  ({m['graded']} graded of {m['n']})",
        f"  numeric within 1% {m['numeric_within_1pct']}",
        (
            f"  abstention recall {m['abstention_recall']}"
            f"  false abstention {m['false_abstention_rate']}"
        ),
        (
            f"  cost ${m['cost_usd']}  latency p50 {m['latency_p50_s']}s"
            f"  p95 {m['latency_p95_s']}s  errors {m['errors']}"
        ),
    ]
    for kind, r in m["retrieval"].items():
        lines.append(
            f"  retrieval {kind:<6} recall@10 {r['recall_at_10']}"
            f"  answer-bearing {r['answer_bearing_recall_at_10']}"
            f"  MRR {r['mrr']}  ({r['n']} rows)"
        )
    for tag, t in m["by_tag"].items():
        lines.append(f"    {tag:<18} {t['accuracy']}  ({t['graded']}/{t['n']})")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run one config on a dataset split.")
    parser.add_argument("--split", choices=["dev", "test"], default="dev")
    parser.add_argument("--config", type=Path, default=Path("configs/baseline.yaml"))
    parser.add_argument("--repeats", type=int, default=1)
    args = parser.parse_args(argv)

    config = load_config(args.config)
    data = dataset_path(args.split)
    data_dir = Path(os.environ.get("DATA_DIR", "data"))
    questions = load(data)
    commit, dirty = git_state()
    started = datetime.now(UTC)
    run_id = f"{started:%Y%m%dT%H%M%SZ}_{config['name']}_{commit[:7]}"
    if dirty:
        print("warning: uncommitted changes; this run is not reproducible from its SHA")

    index_id, index = index_record(config, data_dir)

    if args.split != "dev":
        tracing.disable()  # held-out questions never leave the machine via traces
    system = SYSTEMS[config["system"]](config)
    try:
        rows = run_questions(
            system, questions, args.repeats, run_id, [config["name"], args.split]
        )
    finally:
        tracing.flush()
    run = {
        "run_id": run_id,
        "split": args.split,
        "started_at": started.isoformat(timespec="seconds"),
        "finished_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "commit": commit,
        "dirty": dirty,
        "index_id": index_id,
        "index": index,
        "config_file": args.config.as_posix(),
        "config": config,
        "system": config["system"],
        "models": config.get("models") or {},
        "prompts": prompt_files(config.get("prompts") or {}),
        "dataset_sha256": sha256(data.read_bytes()),
        "n_questions": len(questions),
        "repeats": args.repeats,
        "metrics": metrics(
            rows, questions, {c["chunk_id"]: c["text"] for c in load_chunks(data_dir)}
        ),
    }
    out = RESULTS_DIR / args.split / run_id
    out.mkdir(parents=True)
    (out / "run.json").write_text(json.dumps(run, indent=2) + "\n", encoding="utf-8")
    (out / "answers.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8"
    )
    print(summary(run))
    print(f"wrote {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
