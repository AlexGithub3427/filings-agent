"""AGT-1: single-shot RAG baseline. Retrieve the top k chunks, then answer once.

No tools, no calculator: the floor every agent must beat. With ``output: text``
(the default) the model's free-text answer is parsed for citations (chunk evidence
IDs) and for abstention ("Not in the filings." at the start). With ``output:
structured`` the model returns an ``Answer`` (AGT-2), validated with one repair
retry, that may cite only the retrieved chunks.
"""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path
from typing import Any

from agents.schemas import Answer, parse_with_repair
from agents.system import SystemAnswer
from llm import tracing
from llm.client import LLMClient
from retrieval.search import BM25, Dense, Hit, load_chunks

PROMPTS_DIR = Path("llm/prompts")
ABSTAIN_PREFIX = "not in the filings"
_CITATION = re.compile(r"chunk:\d{10}-\d{2}-\d{6}:\d+")


def build_user_message(question: str, hits: list[Hit]) -> str:
    """Excerpts as delimited data (D-OBS-3), then the question."""
    parts = []
    for h in hits:
        text = h.chunk["text"].replace("</excerpt", "<\\/excerpt")
        source = h.chunk["header"].replace('"', "'")
        parts.append(
            f'<excerpt id="{h.chunk_id}" source="{source}">\n{text}\n</excerpt>'
        )
    return "\n\n".join(parts) + f"\n\n<question>{question}</question>"


def parse_answer(text: str, cost_usd: float = 0.0) -> SystemAnswer:
    cited = list(dict.fromkeys(_CITATION.findall(text)))  # unique, in order
    abstained = text.strip().lower().startswith(ABSTAIN_PREFIX)
    return SystemAnswer(text, abstained, cited, cost_usd)


class RagBaseline:
    def __init__(
        self,
        config: dict[str, Any],
        llm: LLMClient | None = None,
        index: BM25 | Dense | None = None,
    ) -> None:
        retrieval = config["retrieval"]
        self.method: str = retrieval["method"]
        if self.method not in ("bm25", "dense"):
            raise ValueError(f"unknown retrieval method {self.method!r}")
        self.top_k: int = retrieval["top_k"]
        self.model: str = config["models"]["answer"]
        self.effort: str = config.get("effort", "medium")
        self.output: str = config.get("output", "text")
        if self.output not in ("text", "structured"):
            raise ValueError(f"unknown output {self.output!r}")
        prompt = PROMPTS_DIR / f"{config['prompts']['answer']}.md"
        self.system_prompt = prompt.read_text(encoding="utf-8")
        self.llm = llm or LLMClient()
        self.index = index or self._build_index(config)

    def _build_index(self, config: dict[str, Any]) -> BM25 | Dense:
        chunks = load_chunks(Path(os.environ.get("DATA_DIR", "data")))
        if self.method == "bm25":
            return BM25(chunks)
        model = config["models"]["embed"]
        return Dense(
            chunks, lambda texts, kind: self.llm.embed(model, texts, kind).vectors
        )

    def answer(self, question: str) -> SystemAnswer:
        with tracing.observe(
            "retrieve",
            as_type="retriever",
            input={"query": question, "method": self.method, "top_k": self.top_k},
        ) as span:
            hits = self.index.search(question, self.top_k)
            span.update(
                output=[{"id": h.chunk_id, "score": round(h.score, 3)} for h in hits]
            )
        retrieved = [h.chunk_id for h in hits]
        user = build_user_message(question, hits)
        if self.output == "structured":
            a, cost = parse_with_repair(
                self.llm,
                self.model,
                self.system_prompt,
                user,
                Answer,
                self.effort,
                context={"allowed_ids": set(retrieved)},
            )
            return SystemAnswer(a.answer, a.abstained, a.evidence_ids, cost, retrieved)
        c = self.llm.complete(self.model, self.system_prompt, user, self.effort)
        return replace(parse_answer(c.text, c.cost_usd), retrieved_ids=retrieved)
