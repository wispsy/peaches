import unittest
from dataclasses import FrozenInstanceError, replace

from parse_py3 import Position, Span

from peaches import (
    Alternative,
    Assessment,
    Assumption,
    Certainty,
    Claim,
    Evidence,
    Observation,
    Recommendation,
)


class AssessmentTests(unittest.TestCase):
    def setUp(self):
        span = Span(Position(1, 0, 0), Position(1, 3, 3))
        self.assessment = Assessment(
            "EXAMPLE001",
            Observation("List comprehension", span),
            evidence=(
                Evidence("syntax", "Constructs a list", span),
                Evidence(
                    "benchmark",
                    "Peak allocation was 3 MiB",
                    certainty=Certainty.MEASURED,
                ),
            ),
            assumptions=(Assumption("single-pass", "The result is consumed once"),),
            inferences=(
                Claim(
                    "Consumption may be lazy",
                    Certainty.INFERRED,
                    ("syntax",),
                    ("single-pass",),
                ),
            ),
            consequences=(
                Claim("Allocates a list", Certainty.ESTABLISHED, ("syntax",)),
                Claim(
                    "Used 3 MiB on the recorded workload",
                    Certainty.MEASURED,
                    ("benchmark",),
                ),
                Claim("Effect on throughput is unknown", Certainty.UNKNOWN),
            ),
            alternatives=(
                Alternative("lazy", "Use a generator", preconditions=("single-pass",)),
            ),
            recommendation=Recommendation(
                "Consider streaming", "lazy", ("single-pass",)
            ),
        )

    def test_queryable_and_frozen_records(self):
        self.assertEqual(self.assessment.consequences[1].certainty, "measured")
        self.assertEqual(self.assessment.recommendation.when, ("single-pass",))
        self.assertEqual(
            self.assessment.evidence[0].span, self.assessment.observation.span
        )
        with self.assertRaises(FrozenInstanceError):
            self.assessment.evidence[0].id = "changed"

    def test_rejects_unsupported_claims_and_dangling_references(self):
        for claim in (
            Claim("Missing evidence", Certainty.INFERRED),
            Claim("Unrecorded evidence", Certainty.INFERRED, ("missing",)),
            Claim(
                "Unrecorded assumption", Certainty.INFERRED, ("syntax",), ("missing",)
            ),
            Claim("Unmeasured claim", Certainty.MEASURED, ("syntax",)),
        ):
            with self.subTest(claim=claim), self.assertRaises(ValueError):
                replace(self.assessment, inferences=(claim,))
        for recommendation in (
            Recommendation("Missing condition", "lazy", ()),
            Recommendation("Unrecorded alternative", "missing", ("single-pass",)),
            Recommendation("Unrecorded condition", "lazy", ("missing",)),
        ):
            with (
                self.subTest(recommendation=recommendation),
                self.assertRaises(ValueError),
            ):
                replace(self.assessment, recommendation=recommendation)
        with self.assertRaisesRegex(ValueError, "nonempty and unique"):
            replace(self.assessment, evidence=self.assessment.evidence * 2)

    def test_recommendations_cover_known_alternative_preconditions(self):
        with self.assertRaisesRegex(ValueError, "Unknown precondition"):
            replace(
                self.assessment,
                alternatives=(
                    Alternative("lazy", "Stream", preconditions=("missing",)),
                ),
            )
        with self.assertRaisesRegex(ValueError, "cover all alternative preconditions"):
            replace(
                self.assessment,
                assumptions=(
                    *self.assessment.assumptions,
                    Assumption("order", "Order is safe"),
                ),
                recommendation=Recommendation("Stream", "lazy", ("order",)),
            )
