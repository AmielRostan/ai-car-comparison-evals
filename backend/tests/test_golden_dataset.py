import pytest
from pydantic import ValidationError

from app.config import REPO_ROOT
from app.schemas.golden import GoldenCase, GoldenDataset

DRAFT = {
    "case_key": "test",
    "category": "test",
    "split": "calibration",
    "language": "es",
    "question": "TEST",
    "expected_behavior": "answer",
}


def test_template_is_valid_and_empty() -> None:
    path = REPO_ROOT / "data" / "golden" / "golden_dataset.json"
    dataset = GoldenDataset.model_validate_json(path.read_text(encoding="utf-8"))
    assert dataset.cases == []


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
