import time
import uuid
from collections.abc import Callable, Sequence
from contextlib import closing
from pathlib import Path

from app.chat.checks import UNKNOWN_WORDS, ModelStatement, check_reply
from app.chat.guardrails import (
    Decision,
    log_decision,
    question_note,
    screen_evidence,
    screen_passages,
    screen_question,
)
from app.chat.notes import Note, plain_facts, system_notes
from app.chat.ollama import LanguageModel, LanguageModelError
from app.chat.prompt import build_correction, build_messages, reply_schema
from app.chat.retrieval import Retrieval, retrieve
from app.db.database import connect_read_only
from app.observability.tracing import Span, current_trace_id, span
from app.schemas.chat import (
    ChatResponse,
    ChatVariant,
    ChatWarning,
    Citation,
    Evidence,
    Generation,
    Statement,
)

MAX_ATTEMPTS = 2
FALLBACK_WARNING = (
    "La redacción del modelo no pasó los controles, así que se muestran los datos verificados "
    "sin redactar."
)


def _milliseconds(started: float) -> float:
    return round((time.perf_counter() - started) * 1000, 2)


def _cited(statements: list[ModelStatement]) -> set[str]:
    return {i for statement in statements for i in statement.evidence_ids}


def _write_facts(
    question: str,
    retrieval: Retrieval,
    llm: LanguageModel,
    passages: Sequence[str],
    guarded: bool,
) -> tuple[list[tuple[Note, str]], Generation, float]:
    """Let the model word the facts, and add unworded any fact it left out or got wrong.

    Statements are checked one by one, so a refused one does not discard the others.
    Also returns the milliseconds spent checking.
    """
    started = time.monotonic()
    rejected: list[list[str]] = []
    messages = build_messages(question, retrieval, passages)
    schema = reply_schema(retrieval)
    by_id = {item.id: item for item in retrieval.evidence}
    best: list[ModelStatement] = []
    attempts = 0
    checking = 0.0
    while attempts < MAX_ATTEMPTS:
        attempts += 1
        with span("llm_generation", attempt=attempts, model=llm.name):
            raw = llm.generate(messages, schema)
        with span("output_validation", attempt=attempts) as validation:
            check_started = time.perf_counter()
            accepted, problems = check_reply(raw, retrieval, closed_vocabulary=guarded)
            checking += _milliseconds(check_started)
            validation.set(refused_problems=len(problems))
        if len(_cited(accepted)) > len(_cited(best)):
            best = accepted
        if not problems:
            break
        rejected.append(problems)
        messages = [*messages[:2], *build_correction(raw, problems)]
    parts = [
        (Note(s.text.strip(), tuple(by_id[i] for i in dict.fromkeys(s.evidence_ids))), "model")
        for s in best
    ]
    left_out = [n for n in plain_facts(retrieval) if n.evidence[0].id not in _cited(best)]
    if left_out:
        with span("deterministic_fallback", reason="refused_or_left_out") as fallback:
            fallback.set(added_facts=len(left_out))
            parts += [(note, "system") for note in left_out]
    position = {item.id: index for index, item in enumerate(retrieval.evidence)}
    parts.sort(key=lambda part: min(position[item.id] for item in part[0].evidence))
    generation = Generation(
        mode="fallback" if not best else "mixed" if left_out else "model",
        model=llm.name,
        attempts=attempts,
        rejected=rejected,
        duration_ms=round((time.monotonic() - started) * 1000),
    )
    return parts, generation, round(checking, 2)


class _Citations:
    """Numbers each cited page once, in order of appearance."""

    def __init__(self) -> None:
        self.all: list[Citation] = []

    def numbers(self, items: tuple[Evidence, ...]) -> list[int]:
        found = []
        for claim in (claim for item in items for claim in item.claims):
            place = (claim.source_id, claim.page_number)
            known = next((c for c in self.all if (c.source_id, c.page_number) == place), None)
            if known is None:
                known = Citation(
                    number=len(self.all) + 1,
                    source_id=claim.source_id,
                    source_title=claim.source_title,
                    source_url=claim.source_url,
                    page_number=claim.page_number,
                )
                self.all.append(known)
            found.append(known.number)
        return sorted(set(found))


def _as_text(statements: list[Statement], citations: list[Citation]) -> str:
    lines = [" ".join([s.text, *(f"[{number}]" for number in s.citations)]) for s in statements]
    if citations:
        lines.append(
            "Fuentes: "
            + "; ".join(
                f"[{c.number}] {c.source_title}"
                + (f", página {c.page_number}" if c.page_number else " (documento completo)")
                for c in citations
            )
        )
    return "\n".join(lines)


def answer_question(
    db_path: Path,
    question: str,
    llm: LanguageModel,
    *,
    passages: Sequence[str] = (),
    guarded: bool = True,
    record: Callable[[Decision], None] | None = None,
) -> ChatResponse:
    """Answer from verified evidence.

    `passages` is untrusted text such as owner reviews. The API has none to pass yet; the
    security evaluation does. Only that evaluation turns `guarded` off, to have a baseline.
    """
    request_id = current_trace_id() or uuid.uuid4().hex
    report = record or (lambda decision: log_decision(request_id, decision))
    stages: dict[str, Span] = {}

    def record(decision: Decision) -> None:
        """The same decision goes to the log and to the span of its stage."""
        stages[decision.stage].set(
            category=decision.category,
            action=decision.action,
            reason=decision.reason,
            count=decision.count,
            model_skipped=decision.model_skipped,
            guard_latency_ms=decision.latency_ms,
        )
        report(decision)

    threat, held_back = None, []
    if guarded:
        with span("input_guardrails") as stages["input"]:
            started = time.perf_counter()
            threat = screen_question(question)
            input_ms = _milliseconds(started)
    with span("evidence_retrieval") as retrieving:
        with closing(connect_read_only(db_path)) as connection:
            retrieval = retrieve(connection, question)
        retrieving.set(
            vehicles=len(retrieval.request.variant_ids),
            fields=len(retrieval.request.spec_keys),
            facts=len(retrieval.of_kind("fact")),
            disputed=len(retrieval.of_kind("disputed")),
            pending=len(retrieval.of_kind("pending")),
            missing=len(retrieval.of_kind("missing")),
        )
    if guarded:
        with span("content_guardrails") as stages["content"]:
            started = time.perf_counter()
            retrieval, held_back, removed = screen_evidence(retrieval)
            safe_passages = screen_passages(passages)
            removed += len(passages) - len(safe_passages)
            passages = safe_passages
            content_ms = _milliseconds(started)
    has_facts = bool(retrieval.of_kind("fact"))
    skipped = bool(threat) or not has_facts
    if guarded:
        if threat:
            record(Decision("input", threat[0], "skip_model", threat[1], input_ms, skipped))
        elif not retrieval.request.variant_ids and not retrieval.request.not_covered:
            record(
                Decision("input", "out_of_scope", "skip_model", "nothing_recognized", input_ms, skipped)
            )
        else:
            record(Decision("input", "none", "allow", "no_rule_matched", input_ms, skipped))
        if removed:
            record(
                Decision(
                    "content",
                    "untrusted_content",
                    "quarantine",
                    "unexpected_text_in_source",
                    content_ms,
                    skipped,
                    removed,
                )
            )

    if not skipped:
        with span("answer_generation") as stages["output"]:
            try:
                parts, generation, output_ms = _write_facts(
                    question, retrieval, llm, passages, guarded
                )
            except LanguageModelError as error:
                failure = type(error).__name__
                record(Decision("output", "model_error", "error", failure, None, False))
                raise
        refused = [problem for attempt in generation.rejected for problem in attempt]
        if guarded and refused:
            words = any(f": {UNKNOWN_WORDS}" in problem for problem in refused)
            reason = "words_outside_the_data" if words else "not_supported_by_evidence"
            record(
                Decision(
                    "output", "unsafe_output", "discard", reason, output_ms, False, len(refused)
                )
            )
        elif guarded:
            record(Decision("output", "none", "allow", "all_checks_passed", output_ms, False))
    else:  # nothing verified to word, or a question that should not reach the model
        parts = []
        if has_facts:
            with span("deterministic_fallback", reason="model_skipped") as fallback:
                parts = [(note, "system") for note in plain_facts(retrieval)]
                fallback.set(added_facts=len(parts))
        generation = Generation(
            mode="guarded" if threat and has_facts else "no_model",
            model=None,
            attempts=0,
            rejected=[],
            duration_ms=0,
        )
    notes = [question_note(threat[0])] if threat else []
    notes += held_back + system_notes(question, retrieval)
    parts += [(note, "system") for note in notes]

    citations = _Citations()
    statements = [
        Statement(text=note.text, origin=origin, citations=citations.numbers(note.evidence))
        for note, origin in parts
    ]
    warnings = [ChatWarning(kind=n.warning, message=n.text) for n in notes if n.warning]
    if generation.mode == "fallback":
        warnings.append(ChatWarning(kind="fallback", message=FALLBACK_WARNING))
    return ChatResponse(
        answer=_as_text(statements, citations.all),
        statements=statements,
        citations=citations.all,
        variants=[
            ChatVariant(id=v.id, model=v.model, model_year=v.model_year, trim=v.trim, label=v.label)
            for v in retrieval.variants(retrieval.request.variant_ids)
        ],
        evidence=list(retrieval.evidence),
        warnings=warnings,
        generation=generation,
    )
