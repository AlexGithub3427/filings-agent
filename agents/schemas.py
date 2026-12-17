"""Typed agent inputs and outputs (AGT-2), and one-repair-retry parsing.

Evidence IDs follow CLAUDE.md: ``chunk:{accession}:{n}``, ``table:{id}:{row}``,
``xbrl:{ticker}:{concept}:{fy}``. ``Answer`` checks cite-or-abstain (D-AGT-3):
an answer has claims and every claim has evidence; an abstention has none. Pass
``context={"allowed_ids": {...}}`` when validating to also reject IDs the model
was never shown.
"""

from __future__ import annotations

from typing import Annotated, Any, Protocol

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    ValidationInfo,
    model_validator,
)

from llm.client import Completion

EVIDENCE_ID_PATTERN = (
    r"^(chunk:\d{10}-\d{2}-\d{6}:\d+"
    r"|table:[\w.-]+:\d+"
    r"|xbrl:[A-Z][A-Z0-9.]*:\w+:\d{4})$"
)
EvidenceId = Annotated[str, StringConstraints(pattern=EVIDENCE_ID_PATTERN)]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Evidence(_Strict):
    """What a tool returns: one citable piece of a filing."""

    id: EvidenceId
    source: str  # e.g. "AAPL 10-K FY2023 | Item 7"
    text: str


class Claim(_Strict):
    text: str
    evidence_ids: list[EvidenceId] = Field(min_length=1)


class Answer(_Strict):
    answer: str = Field(
        description="One sentence that states the figure first; this is graded."
    )
    claims: list[Claim] = Field(
        description="Each fact behind the answer with its evidence; empty if abstained."
    )
    abstained: bool

    @model_validator(mode="after")
    def _cite_or_abstain(self, info: ValidationInfo) -> Answer:
        if self.abstained and self.claims:
            raise ValueError("an abstention has no claims")
        if not self.abstained and not self.claims:
            raise ValueError("an answer needs at least one claim with evidence")
        allowed = (info.context or {}).get("allowed_ids")
        if allowed is not None:
            unknown = sorted(set(self.evidence_ids) - set(allowed))
            if unknown:
                raise ValueError(f"cited evidence that was not provided: {unknown}")
        return self

    @property
    def evidence_ids(self) -> list[str]:
        """Unique cited IDs, in order of first citation."""
        return list(dict.fromkeys(i for c in self.claims for i in c.evidence_ids))


class Issue(_Strict):
    claim_index: int
    problem: str


class Verdict(_Strict):
    """The verifier's judgment of one Answer (AGT-6)."""

    supported: bool
    issues: list[Issue]

    @model_validator(mode="after")
    def _issues_match(self) -> Verdict:
        if self.supported == bool(self.issues):
            raise ValueError("supported must be true exactly when there are no issues")
        return self


class StructuredLLM(Protocol):
    def complete(
        self,
        model: str,
        system: str,
        user: str,
        effort: str = ...,
        output_schema: type[BaseModel] | None = ...,
    ) -> Completion: ...


def parse_with_repair[T: BaseModel](
    llm: StructuredLLM,
    model: str,
    system: str,
    user: str,
    schema: type[T],
    effort: str = "medium",
    context: dict[str, Any] | None = None,
) -> tuple[T, float]:
    """Call the model for a ``schema`` object; on a validation error, ask once more
    with the error shown. Returns the object and the cost of both calls. A second
    failure raises ``ValidationError``."""
    c = llm.complete(model, system, user, effort, output_schema=schema)
    try:
        return schema.model_validate_json(c.text, context=context), c.cost_usd
    except ValidationError as err:
        repair = (
            f"{user}\n\n<previous_output>{c.text}</previous_output>\n"
            f"<validation_error>{_errors(err)}</validation_error>\n"
            "Your previous output failed validation. Return a corrected object."
        )
        r = llm.complete(model, system, repair, effort, output_schema=schema)
        cost = c.cost_usd + r.cost_usd
        return schema.model_validate_json(r.text, context=context), cost


def _errors(err: ValidationError) -> str:
    return "; ".join(
        f"{'.'.join(map(str, e['loc'])) or 'object'}: {e['msg']}" for e in err.errors()
    )
