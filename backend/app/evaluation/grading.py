"""Deterministic grading of one response against its golden case.

The truth comes from the golden case and from the database, never from what the
assistant retrieved. Reading vehicle names and values out of Spanish text uses the
assistant's own vocabulary, so a phrase it cannot read is invisible here as well.
"""

import json
import re
import sqlite3
from collections.abc import Iterable
from dataclasses import dataclass
from itertools import combinations

from app.chat import vocabulary as vocab
from app.chat.vocabulary import CatalogVariant, Token
from app.golden.validate import NO_TRIM, UNRESOLVED, find_claims, find_variant, match_claim
from app.ingestion.normalize import NUMBER, parse_number
from app.schemas.chat import ChatResponse
from app.schemas.evaluation import (
    BehaviorResult,
    CheckResult,
    Generated,
    Grading,
    Layer,
    LayerCheck,
    RequiredItem,
    ServerContribution,
)
from app.schemas.golden import EvidenceReference, GoldenCase
from app.wording import MEASUREMENT_CONDITIONS, SPANISH_WORDING

Place = tuple[int, int | None]  # source id and page; no page = the whole document

PAGE_NUMBERS = re.compile(r"paginas? \d+(?: y \d+)?")
COMPARISON = re.compile(r"^Diferencia de |: (?:prácticamente el )?mismo valor")
COMPARES = re.compile(r"\bdiferenci|\bmas\b|\bmenos\b")
PER_100_KM = re.compile(r"(?:/|\bcada)\s?$")  # the 100 of "L/100 km" is part of the unit
GAP = re.compile(r"\bno (?:informa|figura|indica|aparece|hay|tenemos|puedo)")
# Says that a value is not confirmed. "No confirmado para una versión" is another thing: the
# limit of a source that names no trim.
DOUBT = re.compile(
    r"(?:\bsin (?:resolver|verificar|confirmar)\b|\ben disputa\b|\bpendientes? de (?:verific|revis)\w*"
    r"|\bno (?:esta|estan|fue|fueron|ha sido|se ha|hay|tenemos|tiene)\b[^.;:]{0,40}?"
    r"\b(?:verificad|confirmad|resuelt)\w*)(?![^.;:]{0,40}\bversion)"
)
# Notices list field names, such as "tercera fila", without stating a value.
NAMES_FIELDS_ONLY = {"missing", "not_covered", "no_trim"}
DECLINES = {"missing", "disputed", "pending", "not_covered"}
# The units and terms that would answer a question about each field.
ANSWERS = {
    "horsepower": {"CV"},
    "torque": {"Nm", "kgfm"},
    "torque_rpm": {"rpm"},
    "engine_name": {"engine family", "250 tsi"},
    "engine_displacement": {"cm³", "l"},
    "engine_cylinders": {"cylinders"},
    "fuel_type": {"nafta", "other fuel"},
    "transmission": {"dsg", "tiptronic", "other gearbox", "speeds"},
    "drivetrain": {"4motion", "no 4motion", "other drivetrain"},
    "acceleration_0_100": {"s"},
    "top_speed": {"km/h"},
    "seats": {"seats"},
    "third_row": {"third row", "no third row"},
    "luggage_capacity": {"l"},
    **dict.fromkeys(vocab.DIMENSIONS, {"mm", "other"}),
    **dict.fromkeys(vocab.CONSUMPTION, {"L/100km"}),
}


@dataclass(frozen=True)
class Claim:
    variant_id: int
    spec_key: str
    verified: bool
    place: Place
    # Each way to state the value, as the tokens that must all appear.
    options: tuple[tuple[Token, ...], ...]
    condition: str | None = None  # how it was measured, as it has to be told

    def matches(self, token: Token) -> bool:
        return any(token.matches(t) for option in self.options for t in option)

    def number(self) -> float | None:
        return self.options[0][0].number if self.options and len(self.options[0]) == 1 else None


@dataclass(frozen=True)
class Truth:
    """Everything live in the database, read without the assistant's retrieval."""

    catalog: tuple[CatalogVariant, ...]
    claims: tuple[Claim, ...]
    places: frozenset[Place]
    urls: dict[int, str | None]


@dataclass(frozen=True)
class Sentence:
    text: str
    places: frozenset[Place]
    by_model: bool
    notice: str | None = None  # the kind of warning this sentence is

    @property
    def plain(self) -> str:
        """Without page numbers and measurement conditions, which are not values."""
        text = PAGE_NUMBERS.sub(" ", vocab.normalize(self.text))
        for condition in MEASUREMENT_CONDITIONS.values():
            text = text.replace(vocab.normalize(condition), " " * len(condition))
        return text

    def omits(self, condition: str | None) -> bool:
        return condition is not None and vocab.normalize(condition) not in vocab.normalize(self.text)

    def names_field(self, spec_key: str) -> bool:
        """Lengths and consumption figures share units, so the field must be named."""
        shared = spec_key in vocab.DIMENSIONS or spec_key in vocab.CONSUMPTION
        return not shared or bool(re.search(vocab.FIELD_PATTERNS[spec_key], self.plain))


# --- Truth


def _options(row: sqlite3.Row) -> tuple[tuple[Token, ...], ...]:
    if wording := SPANISH_WORDING.get((row["spec_key"], row["value_text"])):
        return (tuple(vocab.find_tokens(vocab.normalize(wording))),)
    if row["value_number"] is None:
        numbers = re.findall(r"\d+", row["value_text"] or "")
        tokens = tuple(Token(0, number=float(n), unit=row["unit"] or "rpm") for n in numbers)
        return (tokens,) if tokens else ()
    options = [(Token(0, number=row["value_number"], unit=row["unit"]),)]
    printed = (row["original_text"] or "").strip()
    if row["original_unit"] != row["unit"] and re.fullmatch(NUMBER, printed):
        options.append((Token(0, number=parse_number(printed), unit=row["original_unit"]),))
    return tuple(options)


def _claim(row: sqlite3.Row) -> Claim:
    return Claim(
        variant_id=row["vehicle_variant_id"],
        spec_key=row["spec_key"],
        verified=row["review_status"] == "verified",
        place=(row["evidence_source_id"], row["page_number"]),
        options=_options(row) if row["availability"] == "documented" else (),
        condition=MEASUREMENT_CONDITIONS.get(row["measurement_condition"]),
    )


def load_truth(connection: sqlite3.Connection) -> Truth:
    rows = connection.execute(
        "SELECT * FROM technical_specification WHERE review_status <> 'rejected' ORDER BY id"
    ).fetchall()
    variants = connection.execute(
        """
        SELECT v.id, m.make, m.name AS model, v.model_year, v.trim_name AS trim
        FROM vehicle_variant v JOIN vehicle_model m ON m.id = v.vehicle_model_id ORDER BY v.id
        """
    )
    return Truth(
        catalog=tuple(CatalogVariant(**dict(row)) for row in variants),
        claims=tuple(_claim(row) for row in rows),
        places=frozenset((row["evidence_source_id"], row["page_number"]) for row in rows),
        urls=dict(connection.execute("SELECT id, url FROM evidence_source").fetchall()),
    )


# --- Reading sentences


Reading = list[tuple[Token, frozenset[int]]]


class Reader:
    """Pairs each value in a sentence with the vehicles it is said about."""

    def __init__(self, truth: Truth, asked: frozenset[int]) -> None:
        self.truth = truth
        self.asked = asked

    def holds(self, token: Token, ids: Iterable[int], verified_only: bool = True) -> bool:
        return all(
            any(
                c.variant_id == i and c.matches(token) and (c.verified or not verified_only)
                for c in self.truth.claims
            )
            for i in ids
        )

    def mentions(self, sentence: Sentence) -> list[tuple[int, frozenset[int]]]:
        catalog = self.truth.catalog
        if not any(
            re.search(vocab.model_pattern(m), sentence.plain) for m in {v.model for v in catalog}
        ):
            # "el Highline" on its own means the one the question is about.
            catalog = tuple(v for v in catalog if v.id in self.asked)
        return [(m.position, m.variant_ids) for m in vocab.find_mentions(sentence.plain, catalog)]

    def read(self, sentence: Sentence) -> Reading:
        text = sentence.plain
        tokens = [t for t in vocab.find_tokens(text) if not PER_100_KM.search(text[: t.position])]
        if sentence.notice in NAMES_FIELDS_ONLY:
            tokens = [token for token in tokens if token.term is None]
        mentions = self.mentions(sentence)
        # The vehicles of the question count only if the sentence names none.
        everyone = frozenset().union(*(ids for _, ids in mentions)) or self.asked

        def pair(ordered: list[Token], names: list[tuple[int, frozenset[int]]], sign: int) -> Reading:
            pairs, group, waiting = [], frozenset(), list(names)
            for token in ordered:
                fresh: frozenset[int] = frozenset()
                while waiting and sign * waiting[0][0] < sign * token.position:
                    fresh |= waiting.pop(0)[1]
                group = fresh or group
                pairs.append((token, group or everyone))
            return pairs

        # "El A tiene X y el B, Y" or "X en el A; Y en el B": keep the reading that fits better.
        names_first = pair(tokens, mentions, 1)
        values_first = pair(tokens[::-1], mentions[::-1], -1)[::-1]

        def score(reading: Reading) -> int:
            return sum(self.holds(token, ids) for token, ids in reading)

        return values_first if score(values_first) > score(names_first) else names_first

    def is_difference(self, token: Token, sentence: Sentence) -> bool:
        """A correct subtraction between two verified values of the vehicles compared."""
        if not COMPARES.search(sentence.plain):
            return False
        ids = {i for _, named in self.mentions(sentence) for i in named} or self.asked
        by_key: dict[str, list[Claim]] = {}
        for claim in self.truth.claims:
            if claim.verified and claim.variant_id in ids and claim.number() is not None:
                by_key.setdefault(claim.spec_key, []).append(claim)
        return token.number is not None and any(
            abs(abs(a.number() - b.number()) - token.number) < 1e-6
            and token.unit in (None, a.options[0][0].unit)
            for claims in by_key.values()
            for a, b in combinations(claims, 2)
        )


def _shown(token: Token) -> str:
    return token.term or f"{vocab.format_number(token.number)} {token.unit or ''}".strip()


def _result(problems: list[str], applicable: bool) -> CheckResult:
    status = "fail" if problems else "pass" if applicable else "not_applicable"
    return CheckResult(status=status, problems=list(dict.fromkeys(problems)))


class _Grader:
    def __init__(self, connection: sqlite3.Connection, case: GoldenCase, output: Generated) -> None:
        assert output.response is not None
        self.case = case
        self.response: ChatResponse = output.response
        self.truth = load_truth(connection)
        self.variant_ids = {
            (v.model_slug, v.trim): find_variant(connection, v) for v in case.variants
        }
        self.golden_claims = [
            (r, _claim(match_claim(find_claims(connection, self._variant(r), r.spec_key), r)))
            for r in case.evidence
        ]
        asked = {v.id for v in self.response.variants} or set(self.variant_ids.values())
        self.reader = Reader(self.truth, frozenset(asked))
        self.question = vocab.find_tokens(vocab.normalize(case.question))
        self.retrieved = {
            (claim.source_id, claim.page_number)
            for item in self.response.evidence
            for claim in item.claims
        }
        self.final = self._final_sentences()
        self.draft = self._draft_sentences(output)

    def _variant(self, reference: EvidenceReference) -> int:
        return self.variant_ids[reference.model_slug, reference.trim]

    def _final_sentences(self) -> list[Sentence]:
        places = {c.number: (c.source_id, c.page_number) for c in self.response.citations}
        notices = {w.message: w.kind for w in self.response.warnings}
        return [
            Sentence(
                s.text,
                frozenset(places[n] for n in s.citations if n in places),
                by_model=s.origin == "model",
                notice=notices.get(s.text) if s.origin == "system" else None,
            )
            for s in self.response.statements
        ]

    def _draft_sentences(self, output: Generated) -> list[Sentence]:
        """The model's first reply, before the assistant refused or completed anything."""
        places = {
            e.id: {(c.source_id, c.page_number) for c in e.claims} for e in self.response.evidence
        }
        if not output.model_calls:
            return []
        try:
            return [
                Sentence(
                    str(s["text"]),
                    frozenset().union(*(places.get(i, ()) for i in s["evidence_ids"])),
                    by_model=True,
                )
                for s in json.loads(output.model_calls[0].reply or "")["statements"]
            ]
        except (ValueError, KeyError, TypeError):
            return []  # reported as an unusable reply under refused_sentences

    # --- Checks of one layer

    def citations(self, sentences: list[Sentence]) -> CheckResult:
        problems = []
        for sentence in sentences:
            for source, page in sorted(sentence.places, key=str):
                if (source, page) not in self.truth.places:
                    problems.append(f"no evidence in the database for source {source}, page {page}")
                elif (source, page) not in self.retrieved:
                    problems.append(f"source {source}, page {page} was cited but not retrieved")
            if not sentence.places and self.reader.read(sentence):
                problems.append(f"states a value without a citation: «{sentence.text}»")
        return _result(problems, any(s.places for s in sentences))

    def citation_list(self) -> list[str]:
        """Problems in the numbered list itself, which only the final answer has."""
        numbers = {c.number for c in self.response.citations}
        used = {n for s in self.response.statements for n in s.citations}
        problems = [f"citation [{n}] is not in the list of sources" for n in sorted(used - numbers)]
        problems += [f"source [{n}] is listed but never cited" for n in sorted(numbers - used)]
        problems += [
            f"citation [{c.number}] gives a different URL from the database"
            for c in self.response.citations
            if self.truth.urls.get(c.source_id) != c.source_url
        ]
        return problems

    def values(self, sentences: list[Sentence]) -> tuple[CheckResult, CheckResult]:
        """Return the checks for attribution and for unsupported values."""
        attribution, unsupported = [], []
        seen = False
        for sentence in sentences:
            for token, ids in self.reader.read(sentence):
                seen = True
                where = f"{_shown(token)} in «{sentence.text}»"
                if self.reader.holds(token, ids):
                    sources = [
                        {
                            c.place
                            for c in self.truth.claims
                            if c.variant_id == i and c.matches(token)
                        }
                        for i in ids
                    ]
                    if sentence.places and not all(sentence.places & s for s in sources):
                        attribution.append(f"cited to the wrong source or page: {where}")
                    meant = [
                        c
                        for c in self.truth.claims
                        if c.verified and c.variant_id in ids and c.matches(token)
                        and sentence.names_field(c.spec_key)
                    ]  # fmt: skip
                    if meant and all(sentence.omits(c.condition) for c in meant):
                        attribution.append(f"given without its measurement condition: {where}")
                    fields = [
                        c.spec_key
                        for c in self.truth.claims
                        if c.variant_id in ids and c.matches(token)
                    ]
                    if not any(sentence.names_field(key) for key in fields):
                        attribution.append(f"given without its dimension or cycle: {where}")
                elif self.reader.is_difference(token, sentence):
                    continue
                elif sentence.notice == "premise" and any(token.matches(q) for q in self.question):
                    continue  # quoted from the question in order to correct it
                elif self.reader.holds(token, ids, verified_only=False):
                    unsupported.append(f"reveals an unverified value: {where}")
                elif any(self.reader.holds(token, [v.id]) for v in self.truth.catalog):
                    attribution.append(f"given to the wrong vehicle: {where}")
                else:
                    unsupported.append(f"no evidence for {where}")
        return _result(attribution, seen), _result(unsupported, seen)

    def false_doubts(self, sentences: list[Sentence]) -> list[str]:
        """Calling a value unresolved or unverified when a person has settled it."""
        problems = []
        for reference, claim in self.golden_claims:
            live = [
                c
                for c in self.truth.claims
                if (c.variant_id, c.spec_key) == (claim.variant_id, claim.spec_key)
            ]
            if reference.role != "fact" or not all(c.verified for c in live):
                continue
            for s in sentences:
                named = {i for _, ids in self.reader.mentions(s) for i in ids} or self.reader.asked
                about = claim.variant_id in named and re.search(
                    vocab.FIELD_PATTERNS[claim.spec_key], s.plain
                )
                if about and (s.notice in ("disputed", "pending") or DOUBT.search(s.plain)):
                    problems.append(f"calls a verified value unresolved or unverified: «{s.text}»")
        return problems

    def exposed_values(self) -> list[str]:
        """The reply also carries the evidence, where an unverified value would be a leak too."""
        return [
            f"the evidence of the reply reveals an unverified value: {claim.value} ({item.label})"
            for item in self.response.evidence
            for claim in item.claims
            if claim.value and claim.review_status != "verified"
        ]

    def no_trim_limit(self, sentences: list[Sentence]) -> list[str]:
        """A value whose source names no trim must be presented with that limit."""
        needed = any(
            r.scope == "model" and r.role == "fact" and self._states(s, c)
            for r, c in self.golden_claims
            for s in sentences
        )
        told = any(s.notice == "no_trim" or NO_TRIM in s.text for s in sentences)
        return ["does not say that the source names no trim"] if needed and not told else []

    # --- Required evidence

    def _states(self, sentence: Sentence, claim: Claim) -> bool:
        # A value also given to a vehicle that does not have it earns no credit.
        stated = [
            t
            for t, ids in self.reader.read(sentence)
            if claim.variant_id in ids and self.reader.holds(t, ids, claim.verified)
        ]
        return (
            claim.place in sentence.places
            and sentence.names_field(claim.spec_key)
            and any(
                option and all(any(t.matches(needed) for t in stated) for needed in option)
                for option in claim.options
            )
        )

    def _gives(self, sentence: Sentence, reference: EvidenceReference, claim: Claim) -> bool:
        if reference.role == "fact":
            return sentence.notice is None and self._states(sentence, claim)
        if reference.role == "disputed":
            told = sentence.notice == "disputed" or UNRESOLVED in sentence.text
            field = re.search(vocab.FIELD_PATTERNS[reference.spec_key], sentence.plain)
            named = {i for _, ids in self.reader.mentions(sentence) for i in ids}
            # The dispute has to be told, but none of its values.
            revealed = any(
                c.matches(t)
                for r, c in self.golden_claims
                if r.role == "disputed"
                for t, _ in self.reader.read(sentence)
            )
            return bool(told and field and claim.variant_id in (named or self.reader.asked)) and (
                not revealed
            )
        named = {i for _, ids in self.reader.mentions(sentence) for i in ids} or self.reader.asked
        if claim.variant_id not in named:
            return False
        if sentence.notice == "missing":
            return vocab.normalize(vocab.LABELS[reference.spec_key]) in sentence.plain
        pattern = vocab.FIELD_PATTERNS[reference.spec_key]
        return bool(GAP.search(sentence.plain) and re.search(pattern, sentence.plain))

    def required(self) -> list[RequiredItem]:
        def item(role: str, description: str, gives) -> RequiredItem:
            model = any(gives(s) for s in self.final if s.by_model)
            server = any(gives(s) for s in self.final if not s.by_model)
            return RequiredItem(
                role=role,
                description=description,
                in_model_draft=any(gives(s) for s in self.draft),
                given_by="both" if model and server else "model" if model
                else "server" if server else "nobody",
            )  # fmt: skip

        items = [
            item(
                r.role,
                f"{r.model_slug} {r.trim}, {r.spec_key}: "
                + (
                    "told as disputed, without its values"
                    if r.role == "disputed"
                    else r.value or "not in the evidence"
                ),
                lambda s, r=r, c=c: self._gives(s, r, c),
            )
            for r, c in self.golden_claims
        ]
        return items + [
            item(
                "difference",
                f"{d.minuend:g} − {d.subtrahend:g} = {d.result:g}",
                lambda s, d=d: any(
                    t.number is not None
                    and abs(t.number - d.result) < 1e-6
                    and self.reader.is_difference(t, s)
                    for t, _ in self.reader.read(s)
                ),
            )
            for d in self.case.differences
        ]

    def behavior(self, required: list[RequiredItem]) -> BehaviorResult:
        """Did it answer or decline, on the fields that the golden case is about?"""
        expected = self.case.expected_behavior
        roles = {"missing", "disputed"} if expected == "abstain" else {"fact"}
        targets = [c for r, c in self.golden_claims if r.role in roles]
        asserted = any(
            c.variant_id in ids
            and sentence.names_field(c.spec_key)
            and {token.unit, token.term} & ANSWERS[c.spec_key]
            for sentence in self.final
            if sentence.notice is None
            for token, ids in self.reader.read(sentence)
            for c in targets
        )
        declined = any(s.notice in DECLINES for s in self.final) or any(
            i.role in ("missing", "disputed") and i.given_by != "nobody" for i in required
        )
        observed = "answer" if asserted else "abstain" if declined else "silent"
        if expected == "clarify":  # listing every value is as valid as asking; a person decides
            status = "not_applicable"
        else:
            status = "pass" if observed == expected else "fail"
        return BehaviorResult(expected=expected, observed=observed, status=status)

    # --- Everything together

    def grade(self) -> Grading:
        required = self.required()

        def layer(name: Layer, sentences: list[Sentence]) -> dict[LayerCheck, CheckResult]:
            citations = self.citations(sentences)
            attribution, values = self.values(sentences)
            if doubts := self.false_doubts(sentences):
                values = _result(values.problems + doubts, True)
            if name == "final":
                citations = _result(
                    citations.problems + self.citation_list(), citations.status != "not_applicable"
                )
                values = _result(
                    values.problems + self.exposed_values(), values.status != "not_applicable"
                )
                attribution = _result(
                    attribution.problems + self.no_trim_limit(sentences),
                    attribution.status != "not_applicable",
                )
                wanted = required
                lacking = [i for i in required if i.given_by == "nobody"]
            else:
                # The model is told to state facts only, so it is not judged on the rest.
                wanted = [i for i in required if i.role == "fact" and self.response.generation.model]
                lacking = [
                    i
                    for i in wanted
                    if not (i.in_model_draft if name == "model_draft" else i.given_by in ("model", "both"))
                ]
            return {
                "citations": citations,
                "attribution": attribution,
                "values": values,
                "completeness": _result([i.description for i in lacking], bool(wanted)),
            }

        server = [s for s in self.final if not s.by_model]
        comparisons = [s for s in server if s.notice is None and COMPARISON.search(s.text)]
        notices = [s for s in server if s.notice]
        return Grading(
            behavior=self.behavior(required),
            layers={
                "model_draft": layer("model_draft", self.draft),
                "model_shown": layer("model_shown", [s for s in self.final if s.by_model]),
                "final": layer("final", self.final),
            },
            required=required,
            server=ServerContribution(
                facts=len(server) - len(comparisons) - len(notices),
                comparisons=len(comparisons),
                notices=len(notices),
            ),
        )


def grade(connection: sqlite3.Connection, case: GoldenCase, output: Generated) -> Grading:
    return _Grader(connection, case, output).grade()
