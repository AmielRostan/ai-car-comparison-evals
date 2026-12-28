"""Markdown report for case-by-case human review."""

import sqlite3
from collections import Counter
from typing import get_args

from app.golden.validate import find_claims, find_variant, match_claim, validate_dataset
from app.ingestion.documents import SPEC_KEYS
from app.ingestion.report import METHOD_LABELS, STATUS_LABELS, markdown_table
from app.schemas.golden import Category, GoldenCase, GoldenDataset

CATEGORY_LABELS = {
    "specification_lookup": "Exact specification lookup",
    "variant_comparison": "Comparison between variants",
    "multi_fact": "Several verified facts",
    "missing_evidence": "Missing evidence",
    "contradictory_sources": "Contradictory sources",
    "wrong_variant_trap": "Wrong-variant trap",
}
ROLE_LABELS = {"fact": "Fact", "disputed": "⚠ Disputed", "missing": "Missing"}
CASE_STATUS = {"draft": "📝 draft", "approved": "✅ approved", "retired": "🗄 retired"}


def _evidence_rows(connection: sqlite3.Connection, case: GoldenCase) -> list[list[str]]:
    variants = {(v.model_slug, v.trim): find_variant(connection, v) for v in case.variants}
    rows = []
    for reference in case.evidence:
        variant_id = variants.get((reference.model_slug, reference.trim))
        claims = find_claims(connection, variant_id, reference.spec_key) if variant_id else []
        claim = match_claim(claims, reference)
        page = reference.page_number
        link = f"{reference.source_url}#page={page}" if page else reference.source_url
        documented = claim is not None and reference.role != "missing"
        rows.append(
            [
                ROLE_LABELS[reference.role],
                reference.trim + (" (source names no trim)" if reference.scope == "model" else ""),
                SPEC_KEYS.get(reference.spec_key, reference.spec_key),
                reference.value or "—",
                claim["source_excerpt"] if documented else "—",
                f"[page {page}]({link})" if page else f"[document]({link})",
                METHOD_LABELS.get(claim["extraction_method"], "—") if documented else "—",
                "**not found**"
                if claim is None
                else STATUS_LABELS[claim["review_status"]]
                if documented
                else "not given",
            ]
        )
    return rows


def _case_section(connection: sqlite3.Connection, case: GoldenCase, problems: list[str]) -> list[str]:
    lines = [
        f"### {case.case_key}",
        "",
        f"{CATEGORY_LABELS[case.category]} · split `{case.split}` · expected: "
        f"**{case.expected_behavior}** · {CASE_STATUS[case.status]}"
        + (f" by {case.approved_by} at {case.approved_at}" if case.status == "approved" else ""),
        "",
        *(f"- ❌ {problem}" for problem in problems),
        *([""] if problems else []),
        f"**Question:** {case.question}",
        "",
        f"**Reference answer:** {case.reference_answer}",
        "",
        f"**What it tests:** {case.purpose}",
        "",
        "**Variants:**",
        "",
        *(
            f"- {v.model_slug}, {v.model_year}, {v.trim}: {v.engine}, {v.transmission}, "
            f"market {v.market_code}, generation {v.generation}"
            for v in case.variants
        ),
        "",
        *markdown_table(
            ["Role", "Trim", "Field", "Value", "Printed", "Source", "Method", "Review status"],
            _evidence_rows(connection, case),
        ),
    ]
    if case.differences:
        lines += [
            "**Calculated:** "
            + "; ".join(f"{d.minuend:g} − {d.subtrahend:g} = {d.result:g}" for d in case.differences),
            "",
        ]
    lines += [
        "**Evaluation criteria:**",
        "",
        *(f"- `{c.criterion}`: {c.expectation}" for c in case.criteria),
        "",
    ]
    for revision in case.revisions:
        old = revision.previous_approval
        lines += [
            f"**Revised** on {revision.revised_at} by {revision.revised_by}: {revision.reason} "
            f"The earlier version was approved by {old.approved_by} at {old.approved_at} (dataset "
            f"{old.dataset_version}, content `{old.approved_content_sha256[:12]}`).",
            "",
        ]
    if case.status == "draft":
        lines += [f"Approve: `python -m app.golden approve {case.case_key}`", ""]
    return lines


def build_report(connection: sqlite3.Connection, dataset: GoldenDataset) -> str:
    problems: dict[str, list[str]] = {}
    for key, problem in validate_dataset(connection, dataset):
        problems.setdefault(key, []).append(problem)
    claims = Counter(
        "missing" if row["availability"] == "missing" else row["review_status"]
        for row in connection.execute(
            "SELECT availability, review_status FROM technical_specification"
        )
    )
    status = Counter(case.status for case in dataset.cases)
    placed = Counter((case.category, case.split) for case in dataset.cases)
    failures = sum(len(found) for found in problems.values())
    lines = [
        "# Golden dataset review",
        "",
        "Generated by `python -m app.golden report`. Do not edit by hand.",
        "",
        "Draft questions and answers were written by an AI assistant. They are **not ground "
        "truth** until a person approves them.",
        "",
        f"- Dataset {dataset.dataset_version}, rubric {dataset.rubric_version}: "
        f"{len(dataset.cases)} cases ({status['draft']} draft, {status['approved']} approved, "
        f"{status['retired']} retired)",
        f"- Evidence in the database: {claims['verified']} verified, {claims['rejected']} rejected, "
        f"{claims['unreviewed']} unreviewed claims, and {claims['missing']} missing fields",
        f"- Automatic validation: {'passed' if not failures else f'**{failures} problems**'}",
        "",
        *(f"- ❌ {problem}" for problem in problems.get("dataset", [])),
        *([""] if "dataset" in problems else []),
        *markdown_table(
            ["Category", "Calibration", "Test"],
            [
                [
                    CATEGORY_LABELS[category],
                    placed[category, "calibration"],
                    placed[category, "test"],
                ]
                for category in get_args(Category)
            ],
        ),
        "## What to check in each case",
        "",
        "Validation already confirms that cited claims exist with this status, value and page, and "
        "that the answer contains no unsupported number. Check what it cannot:",
        "",
        "1. The question sounds like something a buyer would ask and has one clear reading.",
        "2. The answer gives each value to the right trim, and its comparisons are right.",
        "3. The expected behavior is the one you want from the assistant.",
        "4. The criteria would let two people score a response the same way.",
        "5. Where a source names no trim, the answer does not present the value as specific to one.",
        "",
    ]
    for split, note in (
        ("calibration", "May be used to tune prompts and judges."),
        ("test", "Held out. Review these for correctness, but never tune on them."),
    ):
        lines += [f"## Split: {split}", "", note, ""]
        for case in dataset.cases:
            if case.split == split:
                lines += _case_section(connection, case, problems.get(case.case_key, []))
    return "\n".join(lines).rstrip() + "\n"
