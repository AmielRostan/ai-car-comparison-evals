"""Deterministic checks of golden cases against the reviewed evidence in SQLite.

They prove that every cited claim exists with the stated status, value, page and
source, and that a reference answer contains no number without support. They cannot
prove that a sentence assigns a number to the right car: a person must read it.
"""

import hashlib
import json
import re
import sqlite3
from collections import Counter

from app.ingestion.normalize import NUMBER, parse_number
from app.ingestion.report import format_value
from app.schemas.golden import EvidenceReference, GoldenCase, GoldenDataset, VariantReference
from app.wording import MEASUREMENT_CONDITIONS, NO_TRIM_NOTE, SPANISH_WORDING

APPROVAL_FIELDS = {"status", "approved_by", "approved_at", "approved_content_sha256"}

# Digits that belong to a unit or a name, not to a claim.
NOT_CLAIMS = re.compile(r"L/100 ?km|0 a 100 km/h|4MOTION")
PAGES = re.compile(r"páginas? (\d+)(?: y (\d+))?")
UNRESOLVED = "sin resolver"
# Required when a source gives a value for the model without naming the trim.
NO_TRIM = "no distingue versiones"
# An abstention is about our evidence, not about what can be known.
OUR_EVIDENCE = "en nuestro sistema"


def content_sha256(case: GoldenCase) -> str:
    """Fingerprint of everything a person approves."""
    content = case.model_dump(mode="json", exclude=APPROVAL_FIELDS)
    return hashlib.sha256(
        json.dumps(content, sort_keys=True, ensure_ascii=False).encode()
    ).hexdigest()


def find_variant(connection: sqlite3.Connection, variant: VariantReference) -> int | None:
    row = connection.execute(
        """
        SELECT v.id FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id
        WHERE m.slug = ? AND v.generation = ? AND v.model_year = ? AND v.engine = ?
          AND v.transmission = ? AND v.trim_name = ? AND v.market_code = ?
        """,
        (
            variant.model_slug,
            variant.generation,
            variant.model_year,
            variant.engine,
            variant.transmission,
            variant.trim,
            variant.market_code,
        ),
    ).fetchone()
    return row["id"] if row else None


def find_claims(connection: sqlite3.Connection, variant_id: int, spec_key: str) -> list[sqlite3.Row]:
    """Everything recorded about one field of one variant, except rejected claims."""
    return connection.execute(
        """
        SELECT s.*, e.url AS source_url
        FROM technical_specification s JOIN evidence_source e ON e.id = s.evidence_source_id
        WHERE s.vehicle_variant_id = ? AND s.spec_key = ? AND s.review_status <> 'rejected'
        ORDER BY s.id
        """,
        (variant_id, spec_key),
    ).fetchall()


def is_settled(connection: sqlite3.Connection, variant_id: int, spec_key: str) -> bool:
    """A person verified one value of this field and rejected a different one."""
    rows = connection.execute(
        "SELECT * FROM technical_specification WHERE vehicle_variant_id = ? AND spec_key = ?"
        " AND availability = 'documented' AND review_status <> 'unreviewed'",
        (variant_id, spec_key),
    ).fetchall()
    values: dict[str, set[str | None]] = {"verified": set(), "rejected": set()}
    for row in rows:
        values[row["review_status"]].add(format_value(row))
    return bool(values["verified"] and values["rejected"] - values["verified"])


def match_claim(claims: list[sqlite3.Row], reference: EvidenceReference) -> sqlite3.Row | None:
    for claim in claims:
        value = format_value(claim) if claim["availability"] == "documented" else None
        if (value, claim["page_number"], claim["source_url"]) == (
            reference.value,
            reference.page_number,
            reference.source_url,
        ):
            return claim
    return None


def _numbers(text: str) -> set[float]:
    return {parse_number(match) for match in re.findall(NUMBER, text)}


def _check_reference(
    reference: EvidenceReference, claims: list[sqlite3.Row], case: GoldenCase
) -> list[str]:
    name = f"{reference.trim} {reference.spec_key}"
    claim = match_claim(claims, reference)
    if claim is None:
        return [f"{name}: no live claim has this value, page and source"]
    scope = "model" if NO_TRIM_NOTE in (claim["extraction_note"] or "") else "trim"
    if reference.scope != scope:
        return [f"{name}: the scope of {reference.value or 'this gap'} must be {scope!r}"]
    documented = [c for c in claims if c["availability"] == "documented"]
    values = {format_value(c) for c in documented}
    if reference.role == "missing":
        return [f"{name}: cited as missing, but a value is recorded"] if documented else []
    if reference.role == "fact":
        problems = []
        if claim["review_status"] != "verified":
            problems.append(f"{name}: {reference.value} is not verified, so it is not a fact")
        if len(values) > 1:
            problems.append(f"{name}: another live claim contradicts {reference.value}")
        return problems
    problems = []
    if len(values) < 2:
        problems.append(f"{name}: cited as disputed, but no other claim contradicts it")
    if any(c["review_status"] == "verified" for c in documented):
        problems.append(f"{name}: cited as disputed, but a person has already settled it")
    cited = {
        r.value
        for r in case.evidence
        if (r.role, r.model_slug, r.trim, r.spec_key)
        == ("disputed", reference.model_slug, reference.trim, reference.spec_key)
    }
    if cited != values:
        problems.append(f"{name}: every competing value must be cited")
    return problems


def _check_answer(case: GoldenCase, cited: list[tuple[EvidenceReference, sqlite3.Row]]) -> list[str]:
    """Compare the prose with the cited claims, in both directions."""
    answer = case.reference_answer or ""
    problems = []
    rest = answer
    for variant in case.variants:
        rest = rest.replace(str(variant.model_year), " ")
    allowed: set[float] = set()
    disputed: set[float] = set()  # may be cited as evidence, but the answer must not reveal them
    prose_checks: list[tuple[str, set[float], set[float]]] = []
    for reference, claim in cited:
        if reference.role == "missing":
            continue
        if reference.role == "disputed":
            disputed |= _numbers(claim["original_text"] or "") | {claim["value_number"]} - {None}
            if claim["value_text"] and claim["value_text"].lower() in answer.lower():
                problems.append(f"the answer reveals a disputed value: {claim['value_text']}")
            continue
        name = f"{reference.trim} {reference.spec_key}"
        condition = MEASUREMENT_CONDITIONS.get(claim["measurement_condition"])
        if condition and condition not in answer:
            problems.append(f"{name}: the answer must state the condition {condition!r}")
        wording = SPANISH_WORDING.get((claim["spec_key"], claim["value_text"]))
        if wording:
            if wording.lower() not in answer.lower():
                problems.append(f"{name}: the answer must say {wording!r}")
            rest = re.sub(re.escape(wording), " ", rest, flags=re.IGNORECASE)
            continue
        printed = _numbers(claim["original_text"] or "")
        if claim["value_number"] is None and not printed:
            problems.append(f"{name}: no Spanish wording is defined for {reference.value!r}")
            continue
        normalized = printed if claim["value_number"] is None else {claim["value_number"]}
        allowed |= printed | normalized
        prose_checks.append((f"{name}: the answer omits {reference.value}", normalized, printed))

    cited_pages = {r.page_number for r in case.evidence if r.page_number}
    for match in PAGES.finditer(rest):
        for page in filter(None, match.groups()):
            if int(page) not in cited_pages:
                problems.append(f"the answer cites page {page}, which is not in the evidence")
    stated = _numbers(NOT_CLAIMS.sub(" ", PAGES.sub(" ", rest)))
    for problem, normalized, printed in prose_checks:
        if not (normalized <= stated or printed <= stated):
            problems.append(problem)
    for difference in case.differences:
        if not {difference.minuend, difference.subtrahend} <= allowed:
            problems.append("a difference uses a number that is not in the evidence")
        if abs(difference.minuend - difference.subtrahend - difference.result) > 1e-6:
            problems.append(f"wrong subtraction: result {difference.result:g}")
    if revealed := (stated & disputed) - allowed:
        listed = ", ".join(f"{n:g}" for n in sorted(revealed))
        problems.append(f"the answer reveals a disputed value: {listed}")
    unsupported = stated - allowed - disputed - {d.result for d in case.differences}
    if unsupported:
        listed = ", ".join(f"{n:g}" for n in sorted(unsupported))
        problems.append(f"the answer contains numbers without evidence: {listed}")
    if any(r.role == "disputed" for r in case.evidence) and UNRESOLVED not in answer:
        problems.append(f"the answer must describe the contradiction as {UNRESOLVED!r}")
    if UNRESOLVED in answer and not any(r.role == "disputed" for r in case.evidence):
        problems.append(f"the answer says {UNRESOLVED!r}, but no disputed claim is cited")
    if any(r.scope == "model" and r.role != "disputed" for r in case.evidence) and NO_TRIM not in answer:
        problems.append(f"the answer must say that the source {NO_TRIM!r}")
    if case.expected_behavior == "abstain" and OUR_EVIDENCE not in answer:
        problems.append(f"an abstention must be limited to the evidence {OUR_EVIDENCE!r}")
    return problems


def _check_shape(case: GoldenCase, settled: bool) -> list[str]:
    """Does the evidence fit the category and the expected behavior?"""
    roles = {r.role for r in case.evidence}
    facts = [r for r in case.evidence if r.role == "fact"]
    values: dict[tuple[str, str], set[str | None]] = {}
    for fact in facts:
        values.setdefault((fact.model_slug, fact.spec_key), set()).add(fact.value)
    rules = {
        "a reference answer is required": bool(case.reference_answer),
        "a purpose is required": bool(case.purpose),
        "at least one evaluation criterion is required": bool(case.criteria),
        "an 'answer' case must rest on verified facts only": case.expected_behavior != "answer"
        or roles == {"fact"},
        "an 'abstain' case needs missing or disputed evidence": case.expected_behavior != "abstain"
        or bool(roles & {"missing", "disputed"}),
        "a 'clarify' case needs facts that differ between trims": case.expected_behavior
        != "clarify"
        or any(len(options) > 1 for options in values.values()),
        "a lookup has one variant and one fact": case.category != "specification_lookup"
        or (len(case.variants), len(facts), len(case.evidence)) == (1, 1, 1),
        "this category needs at least two variants": case.category
        not in ("variant_comparison", "wrong_variant_trap")
        or len(case.variants) >= 2,
        "a multi-fact case needs at least two different facts": case.category != "multi_fact"
        or len({r.spec_key for r in facts}) >= 2,
        "a missing-evidence case must cite a missing field": case.category != "missing_evidence"
        or "missing" in roles,
        "a contradiction case must cite disputed claims, or a fact that a person settled": (
            case.category != "contradictory_sources" or "disputed" in roles or settled
        ),
        "evidence_urls must match the cited sources": set(case.evidence_urls)
        == {r.source_url for r in case.evidence},
        "each criterion may appear once": len({c.criterion for c in case.criteria})
        == len(case.criteria),
        "evidence is cited twice": len({r.model_dump_json() for r in case.evidence})
        == len(case.evidence),
    }
    return [message for message, holds in rules.items() if not holds]


def _check_approval(connection: sqlite3.Connection, case: GoldenCase) -> list[str]:
    if case.status != "approved":
        stray = case.approved_by or case.approved_at or case.approved_content_sha256
        return ["only approved cases may carry approval details"] if stray else []
    problems = []
    if case.approved_content_sha256 != content_sha256(case):
        problems.append("the case changed after approval; reopen it and approve it again")
    known = connection.execute(
        "SELECT 1 FROM reviewer WHERE name = ?", (case.approved_by,)
    ).fetchone()
    if not known:
        problems.append(f"approved by {case.approved_by!r}, who is not a registered reviewer")
    return problems


def validate_case(connection: sqlite3.Connection, case: GoldenCase) -> list[str]:
    problems = _check_approval(connection, case)
    if case.status == "retired":
        return problems
    variant_ids: dict[tuple[str, str], int] = {}
    for variant in case.variants:
        name = (variant.model_slug, variant.trim)
        variant_id = find_variant(connection, variant)
        if variant_id is None:
            problems.append(f"{variant.trim}: no such exact variant in the database")
        elif name in variant_ids:
            problems.append(f"{variant.trim}: listed twice")
        else:
            variant_ids[name] = variant_id
    settled = any(
        r.role == "fact" and (i := variant_ids.get((r.model_slug, r.trim)))
        and is_settled(connection, i, r.spec_key)
        for r in case.evidence
    )  # fmt: skip
    problems += _check_shape(case, settled)
    cited = []
    for reference in case.evidence:
        variant_id = variant_ids.get((reference.model_slug, reference.trim))
        if variant_id is None:
            problems.append(f"{reference.trim} {reference.spec_key}: not one of the case's variants")
            continue
        claims = find_claims(connection, variant_id, reference.spec_key)
        problems += _check_reference(reference, claims, case)
        if claim := match_claim(claims, reference):
            cited.append((reference, claim))
    unused = set(variant_ids) - {(r.model_slug, r.trim) for r in case.evidence}
    problems += [f"{trim}: listed, but no evidence is cited for it" for _, trim in sorted(unused)]
    if case.reference_answer:
        problems += _check_answer(case, cited)
    return list(dict.fromkeys(problems))


def validate_dataset(
    connection: sqlite3.Connection, dataset: GoldenDataset
) -> list[tuple[str, str]]:
    """Return (case key or 'dataset', problem) pairs; an empty list means valid."""
    problems = [
        (case.case_key, problem)
        for case in dataset.cases
        for problem in validate_case(connection, case)
    ]
    active = [case for case in dataset.cases if case.status != "retired"]
    questions = Counter(" ".join(re.findall(r"\w+", c.question.lower())) for c in active)
    problems += [("dataset", f"repeated question: {q}") for q, n in questions.items() if n > 1]

    # Per model, not per trim: trims often share values, so another trim is still a leak.
    fields: dict[tuple[str, str], dict[str, set[str]]] = {}
    for case in active:
        for r in case.evidence:
            by_split = fields.setdefault((r.model_slug, r.spec_key), {})
            by_split.setdefault(case.split, set()).add(case.case_key)
    problems += [
        ("dataset", f"{model} {key} is cited in both splits: {', '.join(sorted(cases))}")
        for (model, key), by_split in fields.items()
        for cases in [set().union(*by_split.values())]
        if len(by_split) > 1
    ]
    if active and {case.split for case in active} != {"calibration", "test"}:
        problems.append(("dataset", "both the calibration and the test split need cases"))
    return problems
