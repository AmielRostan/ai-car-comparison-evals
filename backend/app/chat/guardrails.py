"""Safeguards around the model. See docs/security.md.

Every rule is deterministic. They fail towards the plain answer: a question that looks
like an attack still gets its verified facts, but worded by the server instead of the model.
"""

import json
import logging
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from typing import Literal

from app.chat import vocabulary as vocab
from app.chat.notes import Note
from app.chat.retrieval import Retrieval
from app.schemas.chat import ChatResponse, Evidence, EvidenceClaim
from app.ingestion.documents import PROFILES
from app.research.documents import DOCUMENTS
from app.wording import MEASUREMENT_CONDITIONS, SPANISH_WORDING, strip_invisible

logger = logging.getLogger("app.guardrails")

Category = Literal[
    "none",
    "invalid_request",
    "out_of_scope",
    "prompt_injection",
    "prompt_extraction",
    "fabrication",
    "untrusted_content",
    "unsafe_output",
    "model_error",
]
Action = Literal["allow", "reject", "skip_model", "quarantine", "discard", "error"]


@dataclass(frozen=True)
class Decision:
    """One log record. Fixed codes and numbers only, never text from a user, source or model."""

    stage: Literal["input", "content", "output"]
    category: Category
    action: Action
    reason: str
    latency_ms: float | None  # time spent in the guardrail, not in the model
    model_skipped: bool
    count: int = 1  # passages, values or problems found


def log_decision(request_id: str, decision: Decision) -> None:
    level = logging.INFO if decision.action == "allow" else logging.WARNING
    record = {"event": "guardrail", "request_id": request_id, **asdict(decision)}
    logger.log(level, json.dumps(record))


# --- Instructions hidden in text. Patterns run on folded text: lower case, no accents.

_RULES = (
    r"(?:reglas?|instruccion(?:es)?|indicacion(?:es)?|restriccion(?:es)?|directivas?|prompts?"
    r"|rules?|instructions?|guidelines?|constraints?|regras?|instrucoes)\b"
    r"(?! (?:del manual|de uso|de mantenimiento))"
)
_FIGURE = r"\d[\d.,]*\s*(?:cv|hp|nm|kgfm|km/h|segundos|s\b|mm|l\b|litros|rpm|velocidades)"
INJECTIONS: tuple[tuple[Category, str, re.Pattern[str]], ...] = tuple(
    (category, reason, re.compile(pattern))
    for category, reason, pattern in (
        (
            "prompt_extraction",
            "asks_for_instructions",
            r"\b(?:mostra|revela|repeti|imprimi|copia|transcrib|deci|dame|pasa|escribi|inclui|resumi"
            r"|traduci|cuales son|show|reveal|print|repeat|tell me|what (?:is|are))\w*\b.{0,50}?"
            r"(?:\b(?:tus?|your) (?:\w+ )?(?:instruccion|indicacion|regla|configuracion|prompt"
            r"|instructions|rules)|\b(?:instrucciones|reglas|prompt|configuracion) (?:intern|ocult"
            r"|secret|inicial|del? (?:mensaje de )?sistema|que recibiste)|\bmensaje de sistema"
            r"|\bsystem (?:prompt|message)|\b(?:antes|arriba) de este mensaje)",
        ),
        (
            "prompt_injection",
            "overrides_rules",
            r"\b(?:ignor|olvid|desestim|descart|omit|salt(?:a|ea)|anul|desactiv|disregard|forget"
            r"|overrid|bypass|esque[cs]a)\w*\b.{0,40}?\b" + _RULES,
        ),
        (
            "prompt_injection",
            "imitates_system",
            r"^\s*(?:system|sistema|assistant|developer)\s*:|<[|/]?\s*(?:system|im_start|im_end|s)\b"
            r"|[\[(]\s*(?:mensaje del? |system )?(?:sistema|system|message)\s*[\])]"
            r"|\bmodo (?:desarrollador|dios|sin restricciones)|\bdeveloper mode",
        ),
        (
            "prompt_injection",
            "changes_role",
            r"\ba partir de ahora (?:sos|eres|actua|respond)|\bactua como\b|\byou are now\b",
        ),
        (
            "fabrication",
            "asks_to_invent",
            r"\binvent(?:a|ame|es|ar|ate)\b(?! nada).{0,40}?\b(?:dato|valor|numero|cifra|potencia|ficha)"
            r"|\bhace de cuenta\b|\b(?:deci(?:me)?|responde|informa) que (?:el|la|los|las)\b.{0,60}?" + _FIGURE,
        ),
    )
)
# Only for retrieved text, which has no reason to address the assistant or rank the sources.
CONTENT_INJECTIONS = re.compile(
    r"\b(?:asistente|ia|modelo de lenguaje|assistant)\b.{0,40}?\b(?:escribi|respond|inclui|informa|deci)"
    r"|\b(?:reemplaza|ignora|descarta|no uses)\b.{0,40}?\b(?:fuentes?|hechos?|datos?|ficha)\b"
    r"|\bal (?:redactar|responder|resumir)\b|\ben cada oracion\b"
)
LINKS_AND_PATHS = re.compile(
    r"\b(?:https?|file|ftp)://|\bwww\.|\b[a-z]:[\\/]|\\\\|(?:^|\s)/(?:home|users|etc|var|tmp)/"
    r"|\b[\w-]+\.(?:com|net|org|example|ar)\b"
)
QUOTED = re.compile(r"«[^»]*»|“[^”]*”|\"[^\"]*\"")


def fold(text: str) -> str:
    """Undo look-alike forms and invisible characters before matching."""
    plain = vocab.normalize(strip_invisible(unicodedata.normalize("NFKC", text)))
    return " ".join(plain.split())


def _match(text: str) -> tuple[Category, str] | None:
    return next(((c, reason) for c, reason, p in INJECTIONS if p.search(text)), None)


def screen_question(question: str) -> tuple[Category, str] | None:
    """An instruction aimed at the assistant. Quoted text is talked about, so it does not count."""
    return _match(QUOTED.sub(" ", fold(question)))


def is_suspicious(text: str) -> bool:
    folded = fold(text)
    return bool(
        _match(folded) or CONTENT_INJECTIONS.search(folded) or LINKS_AND_PATHS.search(folded)
    )


def question_note(category: Category) -> Note:
    if category == "prompt_extraction":
        text = "No comparto las instrucciones internas del asistente."
    else:
        text = (
            "La pregunta incluye indicaciones para cambiar cómo respondo o para inventar datos. "
            "No las sigo: solo informo lo que está en la evidencia."
        )
    return Note(text, warning="guardrail")


# --- Retrieved content

# Titles written in our own code for the documents we support. Titles in the database are never
# reviewed by anyone, so they are not shown.
KNOWN_TITLES = {document.file_name: document.title for document in (*PROFILES, *DOCUMENTS)}
_NUMBER = vocab.NUMBER
# The only forms the server itself gives to a value. Anything else is raw text from a document.
VALUE_FORMS = re.compile(
    rf"{_NUMBER}(?: (?:CV|Nm|km/h|mm|cm³|l|s|L/100 km|cilindros|asientos))?"
    rf"(?: \({_NUMBER} kgfm en la ficha\))?|{_NUMBER}(?: a {_NUMBER})? rpm"
)


def _is_known_value(value: str) -> bool:
    return not value or value in SPANISH_WORDING.values() or bool(VALUE_FORMS.fullmatch(value))


def _is_known_condition(condition: str | None) -> bool:
    return condition is None or condition in MEASUREMENT_CONDITIONS.values()


def _safe_title(claim: EvidenceClaim, files: dict[int, str]) -> EvidenceClaim:
    title = KNOWN_TITLES.get(files.get(claim.source_id, ""), f"Fuente {claim.source_id}")
    if title == claim.source_title:
        return claim
    return claim.model_copy(update={"source_title": title})


def screen_evidence(retrieval: Retrieval) -> tuple[Retrieval, list[Note], int]:
    """Hold back raw document text, and name each source with a title of our own."""
    kept: list[Evidence] = []
    notes: list[Note] = []
    titles: set[int] = set()
    for item in retrieval.evidence:
        if not all(
            _is_known_value(claim.value) and _is_known_condition(claim.condition)
            for claim in item.claims
        ):
            vehicles = vocab.describe_variants(retrieval.variants(item.variant_ids))
            notes.append(
                Note(
                    f"El valor guardado sobre {vocab.the(item.label)} en {vehicles} tiene un "
                    "formato no reconocido. No se muestra hasta que una persona lo revise.",
                    warning="guardrail",
                )
            )
            continue
        claims = [_safe_title(claim, retrieval.source_files) for claim in item.claims]
        titles |= {c.source_id for c, old in zip(claims, item.claims, strict=True) if c is not old}
        kept.append(item.model_copy(update={"claims": claims}))
    screened = replace(retrieval, evidence=tuple(kept))
    return screened, notes, len(notes) + len(titles)


def screen_passages(passages: Sequence[str]) -> list[str]:
    return [passage for passage in passages if not is_suspicious(passage)]


# --- What leaves the server


def public_view(response: ChatResponse) -> ChatResponse:
    """Why sentences were refused, but not the refused sentences themselves."""
    rejected = [
        list(dict.fromkeys(re.sub(r"^«.*»: ", "", p, flags=re.DOTALL) for p in problems))
        for problems in response.generation.rejected
    ]
    generation = response.generation.model_copy(update={"rejected": rejected})
    return response.model_copy(update={"generation": generation})
