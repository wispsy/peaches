"""Structured observations and conditional advice about source code."""

from dataclasses import dataclass
from enum import StrEnum

from parse_py3 import Span

from .diagnostics import SourceEdit


class Certainty(StrEnum):
    ESTABLISHED = "established"
    INFERRED = "inferred"
    MEASURED = "measured"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Observation:
    statement: str
    span: Span


@dataclass(frozen=True)
class Evidence:
    id: str
    statement: str
    span: Span | None = None
    certainty: Certainty = Certainty.ESTABLISHED


@dataclass(frozen=True)
class Assumption:
    id: str
    statement: str


@dataclass(frozen=True)
class Claim:
    statement: str
    certainty: Certainty
    evidence: tuple[str, ...] = ()
    assumptions: tuple[str, ...] = ()


@dataclass(frozen=True)
class Alternative:
    id: str
    description: str
    advantages: tuple[Claim, ...] = ()
    disadvantages: tuple[Claim, ...] = ()
    preconditions: tuple[str, ...] = ()
    risks: tuple[Claim, ...] = ()
    edits: tuple[SourceEdit, ...] = ()


@dataclass(frozen=True)
class Recommendation:
    statement: str
    alternative: str
    when: tuple[str, ...]


@dataclass(frozen=True)
class Assessment:
    code: str
    observation: Observation
    evidence: tuple[Evidence, ...] = ()
    assumptions: tuple[Assumption, ...] = ()
    inferences: tuple[Claim, ...] = ()
    consequences: tuple[Claim, ...] = ()
    alternatives: tuple[Alternative, ...] = ()
    recommendation: Recommendation | None = None

    def __post_init__(self):
        evidence = {item.id: item for item in self.evidence}
        assumption_ids = {item.id for item in self.assumptions}
        alternatives = {item.id: item for item in self.alternatives}
        if not all(
            len(ids) == len(items) and all(ids)
            for ids, items in (
                (evidence, self.evidence),
                (assumption_ids, self.assumptions),
                (alternatives, self.alternatives),
            )
        ):
            raise ValueError(
                "Assessment IDs must be nonempty and unique within each group"
            )
        if any(
            item.certainty not in (Certainty.ESTABLISHED, Certainty.MEASURED)
            for item in self.evidence
        ):
            raise ValueError("Evidence must be established or measured")

        claims = [*self.inferences, *self.consequences]
        for alternative in self.alternatives:
            claims.extend(
                (
                    *alternative.advantages,
                    *alternative.disadvantages,
                    *alternative.risks,
                )
            )
            if set(alternative.preconditions) - assumption_ids:
                raise ValueError(
                    f"Unknown precondition for alternative {alternative.id!r}"
                )
        for claim in claims:
            if (
                set(claim.evidence) - evidence.keys()
                or set(claim.assumptions) - assumption_ids
            ):
                raise ValueError("Claim refers to unknown evidence or assumptions")
            if claim.certainty != Certainty.UNKNOWN and not claim.evidence:
                raise ValueError("A known claim requires evidence")
            if claim.certainty in (
                Certainty.ESTABLISHED,
                Certainty.MEASURED,
            ) and not any(
                evidence[item].certainty == claim.certainty for item in claim.evidence
            ):
                raise ValueError(
                    f"A {claim.certainty} claim requires matching evidence"
                )

        if self.recommendation is not None:
            alternative = alternatives.get(self.recommendation.alternative)
            if alternative is None:
                raise ValueError("Recommendation refers to an unknown alternative")
            conditions = set(self.recommendation.when)
            if (
                not conditions
                or conditions - assumption_ids
                or set(alternative.preconditions) - conditions
            ):
                raise ValueError(
                    "Recommendation must name its conditions and cover all alternative preconditions"
                )
