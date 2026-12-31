"""The one LLM client (OBS-1): every model call in the project goes through here.

- **Retries and timeouts:** the Anthropic SDK retries rate limits, overloads,
  5xx and connection errors with exponential backoff (``MAX_RETRIES``), and
  each request has a ``TIMEOUT_S`` limit.
- **Refusal fallback:** requests opt into server-side fallbacks, so a safety
  decline is re-run on the default fallback model inside the same call.
- **Response cache:** a JSON file per request under ``LLM_CACHE_DIR``, keyed by a
  hash of the full request. Only complete answers (``end_turn``) are cached.
- **Cost tracking:** cost is computed from ``usage`` and the model that served
  the request. A cache hit returns the original call's cost (so cost per query
  stays comparable across reruns) but adds nothing to ``spent_usd``.
- **Spend cap:** a client stops making new calls once ``spent_usd`` reaches
  ``MAX_SPEND_USD_PER_RUN``. Build one client per eval run.
- **Structured output:** pass a Pydantic model as ``output_schema`` and the
  response is constrained to its JSON schema (``output_config.format``). The
  caller still validates it (``agents.schemas.parse_with_repair``).
- **Tracing:** each call is a Langfuse generation (``llm.tracing``, OBS-2) with
  model, usage and actual spend (zero on a cache hit).
- **Embeddings (RET-1):** ``embed`` calls Voyage in batches and caches one vector
  per (model, input type, text), so a corpus is embedded once and a rebuilt
  index or a repeated query makes no call. Its cost counts toward the spend cap;
  a cache hit costs nothing.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

import anthropic
import voyageai
import voyageai.error
from pydantic import BaseModel

from llm import tracing

MAX_RETRIES = 4
TIMEOUT_S = 120.0
MAX_TOKENS = 16000
FALLBACK_BETA = "server-side-fallback-2026-07-01"

# USD per million tokens: input, output, cache write (5 min), cache read.
PRICES: dict[str, tuple[float, float, float, float]] = {
    "claude-opus-5-5": (4.00, 20.00, 5.00, 0.20),
    "claude-sonnet-5-5": (2.00, 10.00, 2.50, 0.10),
    "claude-sonnet-5": (2.00, 10.00, 2.50, 0.20),
    "claude-haiku-5-5": (0.10, 0.50, 0.125, 0.01),
}
# USD per million input tokens.
EMBED_PRICES: dict[str, float] = {"voyage-finance-2": 0.12}
EMBED_BATCH = 64  # 64 chunks of <= ~1k tokens stay well under Voyage's per-request cap


class FatalLLMError(RuntimeError):
    """Every later call would fail too (no credentials, unknown model, spend cap):
    the eval runner stops instead of scoring each question as an error."""


class SpendCapExceeded(FatalLLMError):
    pass


class IncompleteResponse(RuntimeError):
    """The model stopped before finishing (refusal, max_tokens, ...)."""


@dataclass(frozen=True)
class Completion:
    text: str
    model: str  # the model that served the request (a fallback may differ)
    stop_reason: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    cache_write_tokens: int
    cost_usd: float
    cached: bool = False


@dataclass(frozen=True)
class Embeddings:
    vectors: list[list[float]]  # one per input text, in order
    tokens: int  # tokens actually sent (cache hits count zero)
    cost_usd: float


def cost_usd(
    model: str, inp: int, out: int, cache_write: int, cache_read: int
) -> float:
    if model not in PRICES:
        raise KeyError(f"no price for model {model!r}; add it to llm.client.PRICES")
    p_in, p_out, p_write, p_read = PRICES[model]
    return (
        inp * p_in + out * p_out + cache_write * p_write + cache_read * p_read
    ) / 1e6


class LLMClient:
    def __init__(
        self,
        cache_dir: Path | None = None,
        max_spend_usd: float | None = None,
        sdk: Any = None,
        embed_sdk: Any = None,
    ) -> None:
        self.cache_dir = cache_dir or Path(
            os.environ.get("LLM_CACHE_DIR", "data/cache/llm")
        )
        self.max_spend_usd = max_spend_usd or float(
            os.environ.get("MAX_SPEND_USD_PER_RUN", "5")
        )
        self.spent_usd = 0.0
        self._sdk = sdk
        self._embed_sdk = embed_sdk

    @property
    def sdk(self) -> Any:
        if self._sdk is None:  # built lazily so cache hits need no credentials
            self._sdk = anthropic.Anthropic(max_retries=MAX_RETRIES, timeout=TIMEOUT_S)
        return self._sdk

    @property
    def embed_sdk(self) -> Any:
        if self._embed_sdk is None:
            if not os.environ.get("VOYAGE_API_KEY"):
                raise FatalLLMError("no Voyage credentials: set VOYAGE_API_KEY in .env")
            self._embed_sdk = voyageai.Client(  # type: ignore[attr-defined]
                max_retries=MAX_RETRIES, timeout=TIMEOUT_S
            )
        return self._embed_sdk

    def embed(self, model: str, texts: list[str], input_type: str) -> Embeddings:
        """Embed ``texts`` as ``"document"`` or ``"query"``, one vector each."""
        if model not in EMBED_PRICES:
            raise KeyError(f"no price for model {model!r}; add it to EMBED_PRICES")
        paths = []
        for text in texts:
            req = {"model": model, "input_type": input_type, "text": text}
            key = hashlib.sha256(json.dumps(req, sort_keys=True).encode()).hexdigest()
            paths.append(self.cache_dir / "embed" / key[:2] / f"{key}.json")
        vectors: list[list[float] | None] = [
            json.loads(p.read_text(encoding="utf-8")) if p.exists() else None
            for p in paths
        ]
        missing = [i for i, v in enumerate(vectors) if v is None]
        tokens, cost = 0, 0.0
        with tracing.observe(
            "embed",
            as_type="embedding",
            model=model,
            input={"input_type": input_type, "texts": len(texts)},
        ) as gen:
            for start in range(0, len(missing), EMBED_BATCH):
                batch = missing[start : start + EMBED_BATCH]
                if self.spent_usd >= self.max_spend_usd:
                    raise SpendCapExceeded(
                        f"spent ${self.spent_usd:.2f} of ${self.max_spend_usd:.2f}"
                    )
                try:
                    r = self.embed_sdk.embed(
                        [texts[i] for i in batch],
                        model=model,
                        input_type=input_type,
                        truncation=False,  # fail loudly rather than drop text
                    )
                except voyageai.error.AuthenticationError as err:
                    raise FatalLLMError(str(err)) from err
                batch_cost = r.total_tokens * EMBED_PRICES[model] / 1e6
                tokens, cost = tokens + r.total_tokens, cost + batch_cost
                self.spent_usd += batch_cost
                for i, vec in zip(batch, r.embeddings, strict=True):
                    vectors[i] = vec
                    paths[i].parent.mkdir(parents=True, exist_ok=True)
                    tmp = paths[i].with_suffix(".tmp")
                    tmp.write_text(json.dumps(vec), encoding="utf-8")
                    tmp.replace(paths[i])
            gen.update(
                usage_details={"input": tokens},
                cost_details={"total": cost},
                metadata={"cached": len(texts) - len(missing)},
            )
        return Embeddings([v for v in vectors if v is not None], tokens, cost)

    def complete(
        self,
        model: str,
        system: str,
        user: str,
        effort: str = "medium",
        output_schema: type[BaseModel] | None = None,
    ) -> Completion:
        """One model call, traced as a Langfuse generation (OBS-2)."""
        with tracing.observe(
            "llm",
            as_type="generation",
            model=model,
            input={"system": system, "user": user},
            model_parameters={
                "effort": effort,
                "max_tokens": MAX_TOKENS,
                "output_schema": output_schema.__name__ if output_schema else None,
            },
        ) as gen:
            c = self._complete(model, system, user, effort, output_schema)
            gen.update(
                output=c.text,
                model=c.model,
                usage_details={
                    "input": c.input_tokens,
                    "output": c.output_tokens,
                    "cache_read_input_tokens": c.cache_read_tokens,
                    "cache_creation_input_tokens": c.cache_write_tokens,
                },
                # actual spend: a cache hit cost nothing this time
                cost_details={"total": 0.0 if c.cached else c.cost_usd},
                metadata={"cached": c.cached, "original_cost_usd": c.cost_usd},
            )
            return c

    def _complete(
        self,
        model: str,
        system: str,
        user: str,
        effort: str,
        output_schema: type[BaseModel] | None,
    ) -> Completion:
        output_config: dict[str, Any] = {"effort": effort}
        if output_schema is not None:
            schema = anthropic.transform_schema(output_schema)
            output_config["format"] = {"type": "json_schema", "schema": schema}
        request = {
            "model": model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
            "output_config": output_config,
        }
        key = hashlib.sha256(json.dumps(request, sort_keys=True).encode()).hexdigest()
        path = self.cache_dir / key[:2] / f"{key}.json"
        if path.exists():
            cached = json.loads(path.read_text(encoding="utf-8"))
            return Completion(**{**cached, "cached": True})

        if self.spent_usd >= self.max_spend_usd:
            raise SpendCapExceeded(
                f"spent ${self.spent_usd:.2f} of ${self.max_spend_usd:.2f} this run"
            )
        try:
            response = self.sdk.beta.messages.create(
                **request, betas=[FALLBACK_BETA], fallbacks="default"
            )
        except (
            anthropic.AuthenticationError,
            anthropic.PermissionDeniedError,
            anthropic.NotFoundError,
        ) as err:
            raise FatalLLMError(str(err)) from err
        except TypeError as err:  # the SDK's error when it finds no credentials
            if "authentication method" not in str(err):
                raise
            raise FatalLLMError(
                "no Anthropic credentials: set ANTHROPIC_API_KEY in .env"
            ) from err
        u = response.usage
        reads = u.cache_read_input_tokens or 0
        writes = u.cache_creation_input_tokens or 0
        result = Completion(
            text="".join(b.text for b in response.content if b.type == "text"),
            model=response.model,
            stop_reason=response.stop_reason,
            input_tokens=u.input_tokens,
            output_tokens=u.output_tokens,
            cache_read_tokens=reads,
            cache_write_tokens=writes,
            cost_usd=cost_usd(
                response.model, u.input_tokens, u.output_tokens, writes, reads
            ),
        )
        self.spent_usd += result.cost_usd
        if result.stop_reason != "end_turn":
            raise IncompleteResponse(f"stop_reason={result.stop_reason}")
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(asdict(result)), encoding="utf-8")
        tmp.replace(path)  # atomic: a crash never leaves a half-written entry
        return result
