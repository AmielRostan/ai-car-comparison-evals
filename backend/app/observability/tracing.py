"""Nested spans for one piece of work. Without an active trace, every call here does nothing.

Spans hold numbers and short codes only. Text from users, documents or models cannot be
recorded by mistake: unknown names are dropped and anything with a space is redacted.
"""

import hashlib
import re
import secrets
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from app.observability.store import TraceStore

Workflow = Literal["chat", "evaluation", "judge"]
Status = Literal["ok", "error", "rejected"]
Value = str | int | float | bool | None

ATTRIBUTES = frozenset(
    """
    action added_facts attempt calls category count decision_count disputed facts failed_scores
    fields guard_latency_ms missing mode model model_skipped pending reason refused_problems
    reused_calls retries unusable vehicles
    """.split()
)
SAFE_TEXT = re.compile(r"[\w.:/-]{1,80}")
# By class name, so that this module depends on no other. The message is never stored.
ERROR_CATEGORIES = {
    "LanguageModelTimeout": "model_timeout",
    "LanguageModelError": "model_unavailable",
    "JudgeUnavailable": "judge_unavailable",
    "Error": "database",  # sqlite3.Error
}


def categorize(error: BaseException) -> str:
    names = (kind.__name__ for kind in type(error).__mro__)
    return next((ERROR_CATEGORIES[n] for n in names if n in ERROR_CATEGORIES), "internal")


@dataclass(frozen=True)
class Usage:
    """What Ollama reported. None means that it did not say; nothing is estimated."""

    model: str | None = None
    prompt_tokens: int | None = None
    output_tokens: int | None = None
    total_ms: float | None = None
    load_ms: float | None = None
    prompt_ms: float | None = None
    output_ms: float | None = None

    @classmethod
    def from_ollama(cls, reply: object) -> "Usage":
        found = reply if isinstance(reply, dict) else {}

        def number(name: str) -> int | None:
            value = found.get(name)
            return value if type(value) is int and value >= 0 else None

        def milliseconds(name: str) -> float | None:
            value = number(name)
            return None if value is None else round(value / 1e6, 2)

        model = found.get("model")
        return cls(
            model=model if isinstance(model, str) and SAFE_TEXT.fullmatch(model) else None,
            prompt_tokens=number("prompt_eval_count"),
            output_tokens=number("eval_count"),
            total_ms=milliseconds("total_duration"),
            load_ms=milliseconds("load_duration"),
            prompt_ms=milliseconds("prompt_eval_duration"),
            output_ms=milliseconds("eval_duration"),
        )


@dataclass
class Span:
    name: str
    trace: "Trace | None" = None
    parent_id: str | None = None
    span_id: str = field(default_factory=lambda: secrets.token_hex(8))
    started: float = field(default_factory=time.perf_counter)
    duration_ms: float = 0.0
    status: Status = "ok"
    error_category: str | None = None
    attributes: dict[str, Value] = field(default_factory=dict)
    usage: Usage | None = None

    def set(self, **attributes: Value) -> None:
        for name, value in attributes.items():
            if name in ATTRIBUTES:
                safe = not isinstance(value, str) or SAFE_TEXT.fullmatch(value)
                self.attributes[name] = value if safe else "[redacted]"

    def fail(self, category: str, status: Status = "error") -> None:
        self.status, self.error_category = status, category


@dataclass
class Trace:
    workflow: Workflow
    trace_id: str = field(default_factory=lambda: secrets.token_hex(16))
    started_at: str = field(
        default_factory=lambda: datetime.now(UTC).isoformat(timespec="milliseconds")
    )
    spans: list[Span] = field(default_factory=list)  # the first one is the root
    run_id: str | None = None
    judgment_id: str | None = None
    case_key: str | None = None
    origin_trace_id: str | None = None  # the assistant trace that a judge trace is about
    response_sha256: str | None = None
    # Lets the person who asked, and nobody else, rate the answer and share the question.
    feedback_token_sha256: str | None = None
    question_proof: str | None = None
    saved: bool = False

    @property
    def root(self) -> Span:
        return self.spans[0]

    def allow_feedback(self, token: str, question: str) -> None:
        self.feedback_token_sha256 = hash_token(token)
        self.question_proof = prove_question(token, question)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def prove_question(token: str, question: str) -> str:
    """Checks a question later without storing it. Useless without the token."""
    return hashlib.sha256(f"{token}\n{question}".encode()).hexdigest()


_current: ContextVar[Span | None] = ContextVar("current_span", default=None)


def current_trace_id() -> str | None:
    active = _current.get()
    return active.trace.trace_id if active and active.trace else None


@contextmanager
def _running(new: Span) -> Iterator[Span]:
    mark = _current.set(new)
    try:
        yield new
    except Exception as error:
        new.fail(categorize(error))
        raise
    finally:
        _current.reset(mark)
        new.duration_ms = round((time.perf_counter() - new.started) * 1000, 2)


@contextmanager
def span(name: str, **attributes: Value) -> Iterator[Span]:
    """A step inside the active trace."""
    parent = _current.get()
    if parent is None or parent.trace is None:
        yield Span(name)  # nobody is listening
        return
    new = Span(name, parent.trace, parent.span_id)
    new.set(**attributes)
    parent.trace.spans.append(new)
    with _running(new):
        yield new


@contextmanager
def start_trace(
    name: str, workflow: Workflow, store: "TraceStore | None", **links: str | None
) -> Iterator[Trace]:
    """Run one piece of work and save its trace, also if it fails."""
    trace = Trace(workflow, **links)
    trace.spans.append(Span(name, trace))
    try:
        with _running(trace.root):
            yield trace
    finally:
        if store:
            store.save(trace)


# --- Model usage


def record_usage(reply: object) -> None:
    """Attach what Ollama reported to the model call that is running."""
    active = _current.get()
    if active and active.trace:
        active.usage = Usage.from_ollama(reply)
