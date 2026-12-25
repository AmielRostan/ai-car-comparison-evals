"""What the judge is shown: the sentences of an answer and the evidence, numbered."""

import json
import re
from dataclasses import dataclass
from functools import cached_property

from app.chat.vocabulary import normalize
from app.schemas.evaluation import CaseResult
from app.schemas.golden import GoldenCase
from app.schemas.judging import Target

NUMBER = re.compile(r"(?<![\dxX])\d+(?:[.,]\d+)*(?!\d|[xX]\d|[A-Z]{4})")  # not 4x4 or 4MOTION
THOUSANDS = re.compile(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?")
CITATION = re.compile(r"\[(\w+)\]")


def words(text: str) -> set[str]:
    return set(re.findall(r"\w+", normalize(text)))


def numbers(text: str) -> set[float]:
    """Argentine and plain formats alike: 1.984 and 1984 are equal, and so are 9,5 and 9.5."""
    found = set()
    for text_number in NUMBER.findall(text):
        plain = text_number.replace(".", "") if THOUSANDS.fullmatch(text_number) else text_number
        try:
            found.add(float(plain.replace(",", ".")))
        except ValueError:  # such as 1.2.3
            continue
    return found


def place(title: str, page: int | None) -> str:
    return f"{title}, página {page}" if page else f"{title}, documento completo"


@dataclass(frozen=True)
class Vehicle:
    model: str
    trim: str
    year: int | None

    def __str__(self) -> str:
        return f"{self.model} {self.trim} {self.year or ''}".strip()


@dataclass(frozen=True)
class Record:
    """One line of evidence."""

    vehicle: Vehicle
    field: str
    value: str | None  # None if the evidence does not have it
    verified: bool
    title: str | None = None  # None if only the golden case names the page
    page: int | None = None
    names_trim: bool = True  # False if the value is not tied to one trim

    def __str__(self) -> str:
        if self.value is None:
            return f"{self.vehicle}, {self.field}: MISSING, our evidence does not have it"
        state = "verified" if self.verified else "DISPUTED, not confirmed"
        scope = "" if self.names_trim else "; the source names no trim"
        return f"{self.vehicle}, {self.field}: {self.value} ({state}{scope})"

    def is_at(self, cited: str) -> bool:
        """Whether a cited place is where this value comes from."""
        if self.title is not None:
            return cited == place(self.title, self.page)
        return self.page is None or cited.endswith(f", página {self.page}")


def _named(sentence: str, vehicles: list[Vehicle]) -> list[Vehicle]:
    """The vehicles that a sentence names. 'Highline' alone may stand for several."""
    said = words(sentence)
    found = [v for v in vehicles if words(v.trim) <= said]
    for sure in (lambda v: words(v.model) <= said, lambda v: str(v.year) in said):
        found = list(filter(sure, found)) or found
    return found


@dataclass(frozen=True)
class Material:
    question: str
    sentences: dict[str, str]
    records: dict[str, Record]
    sources: dict[str, str]  # what each citation number stands for

    @cached_property
    def vehicles(self) -> list[Vehicle]:
        return list(dict.fromkeys(r.vehicle for r in self.records.values()))

    @cached_property
    def fields(self) -> list[str]:
        return list(dict.fromkeys(r.field for r in self.records.values()))

    def named(self, key: str) -> list[Vehicle]:
        return _named(self.sentences[key], self.vehicles)

    def cited(self, key: str) -> list[str]:
        """The places a sentence cites. An unknown number stands for no place."""
        numbers_used = CITATION.findall(self.sentences[key])
        return [p for n in numbers_used for p in self.sources.get(n, "").split(" | ") if p]

    def plain(self, key: str) -> str:
        return CITATION.sub("", self.sentences[key]).strip()

    def figures(self, key: str) -> set[float]:
        """The figures a sentence states, without years, pages or numbers in a field's name."""
        text = re.sub(r"p[aá]ginas? \d+(?: y \d+(?![.,]?\d))?|/ ?100 ?km", " ", self.plain(key))
        for name in [*self.fields, "0 a 100"]:
            text = re.sub(re.escape(name), " ", text, flags=re.IGNORECASE)
        years = {float(v.year) for v in self.vehicles if v.year}
        in_names = {n for v in self.vehicles for n in numbers(f"{v.model} {v.trim}")}
        return numbers(text) - years - in_names

    def look_up(self, vehicle: str, field: str) -> dict[str, Record]:
        return {
            key: r
            for key, r in self.records.items()
            if str(r.vehicle) == vehicle and r.field == field
        }


# --- Built from a finished run


def target_text(result: CaseResult, target: Target) -> str | None:
    """The text to judge, or None if there is none."""
    response = result.output.response
    if response is None:
        return None
    if target == "final":
        return response.answer
    if target == "model":
        lines = [
            f"{s.text} {''.join(f'[{n}]' for n in s.citations)}".strip()
            for s in response.statements
            if s.origin == "model"
        ]
        used = {n for s in response.statements if s.origin == "model" for n in s.citations}
        sources = [
            f"[{c.number}] {place(c.source_title, c.page_number)}"
            for c in response.citations
            if c.number in used
        ]
        return "\n".join([*lines, f"Fuentes: {'; '.join(sources)}"]) if lines else None
    return _draft_text(result)


def _draft_text(result: CaseResult) -> str | None:
    calls, evidence = result.output.model_calls, result.output.response.evidence
    if not calls or not calls[0].reply:
        return None
    # The model cites evidence ids, and one of them can stand for several pages.
    places = {
        e.id: " | ".join(dict.fromkeys(place(c.source_title, c.page_number) for c in e.claims))
        for e in evidence
    }
    try:
        statements = json.loads(calls[0].reply)["statements"]
        used = dict.fromkeys(i for s in statements for i in s["evidence_ids"])
        lines = [f"{s['text']} {''.join(f'[{i}]' for i in s['evidence_ids'])}" for s in statements]
    except (ValueError, KeyError, TypeError):
        return calls[0].reply  # unusable, but it is what the model wrote
    sources = "; ".join(f"[{i}] {places[i]}" for i in used if places.get(i))
    return "\n".join([*lines, f"Fuentes: {sources}"]) if lines else None


def list_records(case: GoldenCase, result: CaseResult) -> list[Record]:
    """What the assistant consulted in the database, plus what the case needs and it missed."""
    response, records, covered = result.output.response, [], set()
    trims = {v.id: v for v in response.variants}
    labels = {e.spec_key: e.label for e in response.evidence}
    for e in response.evidence:
        for variant in (trims[i] for i in e.variant_ids if i in trims):
            vehicle = Vehicle(variant.model, variant.trim, variant.model_year)
            if e.kind == "missing":
                records.append(Record(vehicle, e.label, None, False))
                covered.add((variant.model, variant.trim, e.spec_key, None))
                continue
            for c in e.claims:
                records.append(
                    Record(vehicle, e.label, c.value, e.kind == "fact", c.source_title,
                           c.page_number, not c.names_no_trim)
                )  # fmt: skip
                covered.add((variant.model, variant.trim, e.spec_key, c.page_number))
    years = {v.model_slug: v.model_year for v in case.variants}
    for e in case.evidence:
        model = e.model_slug.split("-", 1)[-1].replace("-", " ").title()
        if (model, e.trim, e.spec_key, e.page_number) in covered:
            continue
        vehicle = Vehicle(model, e.trim, years.get(e.model_slug))
        field = labels.get(e.spec_key, e.spec_key.replace("_", " "))
        records.append(
            Record(vehicle, field, e.value, e.role == "fact", None, e.page_number, e.scope == "trim")
        )
    return records


def prepare(case: GoldenCase, result: CaseResult, text: str) -> Material:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    body = [line for line in lines if not line.startswith("Fuentes:")] or lines
    listed = " ".join(line for line in lines if line not in body)
    return Material(
        question=case.question,
        sentences={f"S{n}": line for n, line in enumerate(body, 1)},
        records={f"R{n}": record for n, record in enumerate(list_records(case, result), 1)},
        sources=dict(re.findall(r"\[(\w+)\] (.+?)(?=; \[|$)", listed.removeprefix("Fuentes: "))),
    )
