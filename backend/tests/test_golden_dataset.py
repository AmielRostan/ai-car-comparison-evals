import re
from typing import get_args

import pytest
from pydantic import ValidationError

from app.config import REPO_ROOT
from app.schemas.golden import Criterion, EvidenceReference, GoldenCase

DRAFT = {
    "case_key": "test",
    "category": "specification_lookup",
    "split": "calibration",
    "language": "es",
    "question": "TEST",
    "expected_behavior": "answer",
}


def test_cases_in_the_original_format_still_load() -> None:
    case = GoldenCase(**DRAFT)
    assert case.status == "draft"
    assert (case.evidence, case.criteria, case.differences) == ([], [], [])


def test_criteria_match_the_rubric() -> None:
    rubric = (REPO_ROOT / "docs" / "evaluation-rubric.md").read_text(encoding="utf-8")
    assert re.findall(r"^\| `(\w+)` \|", rubric, re.MULTILINE) == list(get_args(Criterion))


@pytest.mark.parametrize(
    ("role", "value", "page", "valid"),
    [
        ("fact", "1 mm", 1, True),
        ("fact", None, None, False),
        ("disputed", "1 mm", None, False),
        ("missing", None, None, True),
        ("missing", "1 mm", 1, False),
    ],
)
def test_only_missing_evidence_lacks_a_value(
    role: str, value: str | None, page: int | None, valid: bool
) -> None:
    fields = {
        "role": role,
        "model_slug": "test",
        "trim": "TEST",
        "spec_key": "test",
        "value": value,
        "page_number": page,
        "source_url": "https://example.invalid",
    }
    if valid:
        EvidenceReference(**fields)
    else:
        with pytest.raises(ValidationError):
            EvidenceReference(**fields)


def test_approved_answer_requires_approval_and_evidence() -> None:
    GoldenCase(**DRAFT)
    with pytest.raises(ValidationError, match="approved cases need"):
        GoldenCase(**DRAFT, status="approved")
    with pytest.raises(ValidationError, match="evidence URL"):
        GoldenCase(
            **DRAFT,
            status="approved",
            reference_answer="TEST",
            approved_by="tester",
            approved_at="2000-01-01",
        )
