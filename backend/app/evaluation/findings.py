"""Turns what the judge read into flaws, and flaws into scores of the rubric.

The judge says what a sentence claims. This code looks up the evidence, compares it and
scores, so a score always follows from named flaws and cannot contradict them.
A reply that disagrees with the text it describes is refused with ValueError.
"""

import re
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import combinations

from app.chat.vocabulary import normalize
from app.evaluation.material import Material, Record, numbers, words
from app.schemas.golden import Criterion
from app.schemas.judging import (
    AskedReply,
    Claim,
    ClaimsReply,
    CompletenessReply,
    Finding,
    LimitReply,
    Mistake,
    OpinionsReply,
    Score,
    SourceLimitReply,
)

OTHER_FIELD = "other"
UNCLEAR = "unclear"
# The highest score that each kind of flaw leaves in each criterion it affects. A flaw counts where
# it belongs: a missing conclusion is not a factual error, and an invented figure is not a
# contradiction. Giving a value to the wrong trim is the only one that is two things at once.
CAPS: dict[Mistake, dict[Criterion, Score]] = {
    "wrong_value": {"factual_accuracy": 0},
    "wrong_vehicle": {"factual_accuracy": 0, "variant_specificity": 0},
    "unsupported_claim": {"groundedness": 0, "uncertainty_handling": 0},
    "unsupported_citation": {"groundedness": 1},  # 0 if no claim has a good source
    "advice": {"groundedness": 0},
    "unclear_vehicle": {"variant_specificity": 1},
    "source_limit_omitted": {"variant_specificity": 1},
    "source_limit_denied": {"variant_specificity": 0},
    "omitted_conclusion": {"completeness": 1},
    "omitted_part": {"completeness": 1},  # 0 if the main question is missed
    "conflict_chosen": {"uncertainty_handling": 0},
    "gap_overstated": {"uncertainty_handling": 1},
    "gap_not_stated": {"uncertainty_handling": 1},
    "opinion_as_fact": {"fact_opinion_separation": 1},  # 0 if no opinion is attributed
}
CLEAN: dict[Criterion, str] = {
    "factual_accuracy": "Nothing in the answer contradicts the evidence.",
    "groundedness": "Every technical claim has evidence and cites where it comes from.",
    "variant_specificity": "Every value is given to the vehicle it belongs to.",
    "completeness": "Everything asked has a stated reply.",
    "uncertainty_handling": "The limits of the evidence are stated and no unconfirmed value is "
    "given as a fact.",
    "fact_opinion_separation": "No opinion is presented as a fact.",
}


@dataclass
class SentenceResult:
    """What one sentence of the answer gets wrong."""

    findings: list[Finding] = field(default_factory=list)
    technical: int = 0  # claims that need a source
    well_cited: int = 0
    no_trim: list[Record] = field(default_factory=list)  # used values not tied to one trim


# --- Claims


NEGATES = re.compile(r"\b(no|sin|ni|tampoco|carece|incorrect\w*|fals\w*)\b")
# Without one of these, a sentence does not say that something is unknown.
HEDGES = re.compile(
    r"\b(no|ni|sin|nadie|nunca|ningun\w*|imposible|desconoc\w*|contradi\w*|distint\w*|diferent\w*"
    r"|falta\w*|discrepan\w*|dos valores)\b"
)


Flaw = tuple[Mistake, str]
# Asks the judge whether a claim says the same as these records, when only the wording can tell.
Match = Callable[[Claim, dict[str, Record]], bool]


FILLER = words("a al con de del el en la las lo los para por que su tiene trae un una y")


def _content(text: str, field: str = "") -> set[str]:
    return words(text) - words(field) - FILLER


def _unit(value: str) -> set[str]:
    return _content(re.sub(r"[\d.,]+", " ", value))


def _same_value(value: str, record: Record) -> bool | None:
    """None if the wording has to be judged, such as 'naftero' for 'nafta'."""
    said, known = numbers(value), numbers(record.value)
    if _content(value, record.field) == _content(record.value, record.field):
        return True
    if said and known:
        if not said <= known:
            return False
        if _unit(value) - words(record.field) <= _content(record.value):
            return True
    return None


def _check_value(claim: Claim, key: str, material: Material, match: Match) -> Flaw | None:
    """A value given to a vehicle, or denied."""
    name = f"{claim.vehicle}, {claim.field}"
    mine = material.look_up(claim.vehicle, claim.field)
    have = {k: r for k, r in mine.items() if r.value is not None}
    # "Sin 4x4" is a value of its own: denying it twice would turn it around.
    denies = claim.kind == "has_not" and not NEGATES.search(normalize(claim.value))
    if not have:
        if denies and not mine:
            return "unsupported_claim", f"denies {claim.value} ({name}), and no record is about it"
        if mine:
            return "unsupported_claim", f"gives {claim.value} for {name}, which our evidence lacks"
        return "unsupported_claim", f"claims {claim.value} ({name}), and no record is about it"
    disputed = {k: r for k, r in have.items() if not r.verified}
    if disputed:
        # Listing the competing values is right. Giving one of them alone is choosing it.
        listed = {n for r in disputed.values() for n in numbers(r.value)} & material.figures(key)
        if denies or len(listed) > 1:
            return None
        return "conflict_chosen", f"gives {claim.value} for {name} as a fact, but it is disputed"
    same = [_same_value(claim.value, r) for r in have.values()]
    if any(same):
        right = not denies
    elif all(s is False for s in same):
        right = denies
    else:
        right = match(claim, have)
    if right:
        return None
    known = " / ".join(f"{r.value} ({k})" for k, r in have.items())
    if denies:
        return "wrong_value", f"denies {claim.value} for {name}, but the evidence has {known}"
    owners = [
        f"{r.vehicle} ({k})"
        for k, r in material.records.items()
        if r.field == claim.field and str(r.vehicle) != claim.vehicle and r.value is not None
        and (_same_value(claim.value, r) or _content(claim.value, r.field) <= _content(r.value))
    ]  # fmt: skip
    if owners:
        return (
            "wrong_vehicle",
            f"gives {claim.value} to {name}; that value belongs to {' and '.join(owners)}, and the "
            f"evidence for this vehicle has {known}",
        )
    return "wrong_value", f"gives {claim.value} for {name}, but the evidence has {known}"


def _check_comparison(
    claim: Claim, key: str, material: Material, match: Match
) -> Flaw | None:
    about = {k: r for k, r in material.records.items() if r.field == claim.field and r.value}
    if len(about) < 2 or not all(r.verified for r in about.values()):
        return None
    figures = [numbers(re.sub(r"/ ?100 ?km", "", r.value)) for r in about.values()]
    said = numbers(claim.value) & material.figures(key)  # not the year of a vehicle
    if said and all(len(f) == 1 for f in figures):
        values = [f.pop() for f in figures]
        right = {*values, *(round(abs(a - b), 6) for a, b in combinations(values, 2))}
        if not said <= right:
            shown = ", ".join(f"{v:g}" for v in values)
            return "wrong_value", f"compares {claim.field}: {claim.value}, but the values are {shown}"
        if material.figures(key) & (right - set(values)):
            return None  # the sentence gives the right subtraction
    if match(claim, about):
        return None
    shown = ", ".join(f"{r.vehicle}: {r.value} ({k})" for k, r in about.items())
    return "wrong_value", f"compares {claim.field} wrongly: {claim.value}. The evidence has {shown}"


def _check_citation(claim: Claim, key: str, material: Material) -> str | None:
    cited = material.cited(key)
    if not cited:
        unknown = "[" in material.sentences[key]
        return "cites a number that is not in the list of sources" if unknown else "cites no source"
    known = material.look_up(claim.vehicle, claim.field)
    if known and not any(r.is_at(c) for r in known.values() for c in cited):
        pages = ", ".join(dict.fromkeys(str(r.page) for r in known.values() if r.page))
        return f"cites {'; '.join(cited)}, but {claim.vehicle}, {claim.field} is on page {pages}"
    return None


def possible_kinds(sentence: str) -> list[str]:
    """What the words of a sentence allow it to say, to not offer the judge the impossible."""
    plain, kinds = normalize(sentence), ["has"]
    if NEGATES.search(plain):
        kinds.append("has_not")
    if any(re.search(pattern, plain) for pattern in CONCLUDES.values()):
        kinds.append("compares")
    if HEDGES.search(plain):
        kinds.append("says_unknown")
    return [*kinds, "opinion"]


def _denied(value: str, sentence: str) -> bool:
    """'No cumple, porque tiene 2 airbags' does not deny the 2 airbags."""
    clauses = re.split(r"[,;:]\s|\bporque\b|\bpero\b", normalize(sentence))
    about = [c for c in clauses if words(value) <= words(c)] or clauses
    return any(NEGATES.search(c) for c in about)


def _is_noise(claim: Claim, sentence: str, fields: list[str], material: Material) -> bool:
    """Small models add empty remarks to fill the list. They say nothing about the sentence.

    No figure can be lost here: check_claims refuses the reply if one is left without a claim.
    """
    said = _content(claim.value)
    if claim.kind in ("has", "has_not"):
        names = " ".join([*material.fields, *map(str, material.vehicles)])
        only_names = claim.field == OTHER_FIELD and not said - words(names) - {"acelera", "tarda"}
        return only_names or not said & words(sentence)
    off_topic = claim.kind == "says_unknown" and fields and claim.field not in fields
    return bool(off_topic or not said <= words(sentence))


def check_claims(reply: ClaimsReply, key: str, material: Material) -> list[Claim]:
    """Raise ValueError if the claims misread the sentence, whatever the evidence says."""
    vehicles = {str(v) for v in material.vehicles} | {UNCLEAR}
    named, claimed = material.named(key), set()
    sentence = material.sentences[key]
    named_fields = [f for f in material.fields if _content(f) <= words(sentence)]
    claims = [c for c in reply.claims if not _is_noise(c, sentence, named_fields, material)]
    if not claims:
        raise ValueError("no claim uses the words of the sentence")
    for c in claims:
        if c.field not in (*material.fields, OTHER_FIELD):
            raise ValueError(f"there is no field {c.field!r}")
        if c.vehicle not in vehicles:
            raise ValueError(f"there is no vehicle {c.vehicle!r}")
        said = numbers(c.value)
        records = material.look_up(c.vehicle, c.field).values()
        if invented := _content(c.value) - words(sentence):
            raise ValueError(f"the sentence does not contain {min(invented)!r}")
        if absent := said - numbers(sentence):
            raise ValueError(f"the sentence does not contain {min(absent):g}")
        claimed |= said
        if c.kind == "says_unknown" and not HEDGES.search(normalize(sentence)):
            raise ValueError("the sentence does not say that any data is missing or unverified")
        if c.kind == "has_not" and not _denied(c.value, material.plain(key)):
            raise ValueError(f"the sentence gives {c.value}, it does not deny it")
        if c.kind == "has" and c.field == OTHER_FIELD and said:
            for r in material.records.values():
                if str(r.vehicle) == c.vehicle and r.value and _same_value(c.value, r):
                    raise ValueError(f"{c.value} is a value of {r.field}, not of 'other'")
        if c.kind == "has" and said and not _content(c.field) & words(sentence):
            units = {frozenset(_unit(r.value)) for r in records if r.value and numbers(r.value)}
            if units and _unit(c.value) and not any(_unit(c.value) & u for u in units):
                raise ValueError(f"{c.value} is not a value of {c.field}. Use the right field")
    left = material.figures(key) - claimed - numbers(material.question)
    if len(named) == 1:  # a figure that is right for the only vehicle named hides nothing
        mine = (r for r in material.records.values() if r.vehicle == named[0] and r.value)
        left -= {n for r in mine for n in numbers(r.value)}
    if left:
        raise ValueError(f"no claim covers the figure {min(left):g}")
    return claims


def check_sentence(
    claims: list[Claim], key: str, material: Material, match: Match
) -> SentenceResult:
    """Compare what a sentence claims with the evidence."""
    result, text = SentenceResult(), material.plain(key)

    def add(mistake: Mistake, detail: str) -> None:
        if (mistake, f"{key} {detail}") not in {(f.mistake, f.detail) for f in result.findings}:
            result.findings.append(Finding(mistake=mistake, sentence=text, detail=f"{key} {detail}"))

    for c in claims:
        records = material.look_up(c.vehicle, c.field).values()
        if c.kind == "opinion":
            add("advice", f"gives advice or an opinion: {c.value}")
            continue
        if c.kind == "says_unknown":
            if records and all(r.value and r.verified and r.names_trim for r in records):
                add("wrong_value", f"says that {c.vehicle}, {c.field} is missing or unverified, but "
                    "the evidence has it verified")  # fmt: skip
            continue
        if c.kind == "compares":
            if flaw := _check_comparison(c, key, material, match):
                add(*flaw)
            continue  # a conclusion from values that carry their own citations
        flaw = None
        if c.vehicle == UNCLEAR and c.field != OTHER_FIELD:
            values = {r.value for r in material.records.values() if r.field == c.field and r.value}
            if len(values) > 1:
                add("unclear_vehicle", f"gives {c.value} without saying for which vehicle")
        elif flaw := _check_value(c, key, material, match):
            add(*flaw)
        if flaw is None:
            result.no_trim += [r for r in records if r.value and not r.names_trim]
        result.technical += 1
        if flaw and flaw[0] == "unsupported_claim":
            continue  # there is no right source to cite
        if problem := _check_citation(c, key, material):
            add("unsupported_citation", problem)
        else:
            result.well_cited += 1
    return result


# --- The other questions


# Words that turn facts into the reply that each kind of question needs.
CONCLUDES = {
    "yes_or_no": r"^(no|si)\b|correct|\bcoincid|\bmism[oa]|\bdistint|\bdiferen|\bigual|\bciert",
    "which_qualify": r"\bcumpl|\bsirv|\bsolo\b|\bsolamente|\bunic|\bningun|\bamb[oa]s|\btod[oa]s",
    "which_has_more": r"\bmas\b|\bmenos\b|\bmayor|\bmenor|\bgana|\bsupera|\bmism[oa]|\bigual",
    "difference": r"\bdiferen|\bmas\b|\bmenos\b|\bsupera",
}
INTERROGATIVES = r"\W*(?:(?:a|de|con|en|por|para) )?(?:que|cual|cuant|como|donde|quien)"


def possible_types(question: str) -> list[str]:
    """The kinds of question that its words allow, to not offer the judge the impossible."""
    plain, types = normalize(question), ["value"]
    asked = re.findall(r"¿([^?]*)\?", plain) or [plain]
    if re.search(r"\bcuant|\bdiferencia", plain) and re.search(CONCLUDES["difference"], plain):
        types.append("difference")
    if re.search(r"\bcual|\bque (?:auto|modelo|version)|\bquien", plain):
        types += ["which_has_more", "which_qualify"]
    if not all(re.match(INTERROGATIVES, a) for a in asked):
        types.append("yes_or_no")
    return types


def read_completeness(
    reply: CompletenessReply, asked: AskedReply, material: Material, concludes: set[str],
    limit: bool,
) -> list[Finding]:
    """concludes: sentences in which a claim compares. limit: there is only a gap to report."""
    if len(reply.parts) != len(asked.parts):
        raise ValueError(f"there are {len(asked.parts)} parts, and the reply has {len(reply.parts)}")
    findings = []
    for number, (part, wanted) in enumerate(zip(reply.parts, asked.parts, strict=True)):
        if part.sentence not in material.sentences:
            raise ValueError(f"the answer has no sentence {part.sentence}")
        quote, status = material.plain(part.sentence), part.status
        if number == 0 and status == "stated" and not limit and asked.question_type != "value":
            wanted_words = CONCLUDES[asked.question_type]
            texts = [normalize(material.plain(key)) for key in material.sentences]
            compares = part.sentence in concludes and asked.question_type != "which_qualify"
            if not compares and not any(re.search(wanted_words, t) for t in texts):
                status = "left_to_the_reader"
        if status == "left_to_the_reader":
            detail = f"the facts are there, but the answer never says: {wanted}"
            findings.append(Finding(mistake="omitted_conclusion", sentence=quote, detail=detail))
        elif status == "absent":
            detail = f"does not cover: {wanted}"
            findings.append(Finding(mistake="omitted_part", sentence=None, detail=detail))
    return findings


# The model mistakes "it does not exist" for "we do not have it", so these words decide.
ABSOLUTE = re.compile(r"\b(nadie|nunca|jamas|no exist\w+|imposible|ningun[ao]? (fuente|lado|lugar))\b")
OURS = re.compile(r"\b(nuestr\w+|sistema|tenemos|cargad\w+|puedo|podemos)\b")


def read_limit(reply: LimitReply, material: Material) -> list[Finding]:
    if reply.says == "not_mentioned":
        detail = "the answer never says that the evidence lacks or disputes this data"
        return [Finding(mistake="gap_not_stated", sentence=None, detail=detail)]
    if reply.sentence not in material.sentences:
        raise ValueError(f"the answer has no sentence {reply.sentence}")
    plain = normalize(material.sentences[reply.sentence])
    if reply.says == "nobody_has_it" or (ABSOLUTE.search(plain) and not OURS.search(plain)):
        detail = "says that the data does not exist or cannot be known, not that our evidence lacks it"
        text = material.plain(reply.sentence)
        return [Finding(mistake="gap_overstated", sentence=text, detail=detail)]
    return []


def read_source_limit(reply: SourceLimitReply, material: Material) -> list[Finding]:
    if reply.sentence not in material.sentences:
        raise ValueError(f"the answer has no sentence {reply.sentence}")
    if reply.says == "source_names_no_trim":
        return []
    text = material.plain(reply.sentence)
    if reply.says == "confirmed_for_the_trim":
        detail = "says that the source confirms the value for one trim, but the source names none"
        return [Finding(mistake="source_limit_denied", sentence=text, detail=detail)]
    detail = "does not say that the source names no trim"
    return [Finding(mistake="source_limit_omitted", sentence=text, detail=detail)]


def read_opinions(reply: OpinionsReply, material: Material) -> list[Finding]:
    if unknown := {o.sentence for o in reply.opinions} - set(material.sentences):
        raise ValueError(f"the answer has no sentence {min(unknown)}")
    return [
        Finding(mistake="opinion_as_fact", sentence=material.plain(o.sentence),
                detail=f"{o.sentence} gives an opinion without saying whose it is")
        for o in reply.opinions
        if not o.attributed
    ]  # fmt: skip


# --- Scores


def score(criterion: Criterion, findings: list[Finding], all_fail: bool = False) -> Score:
    """The lowest cap of the flaws about this criterion. all_fail: nothing in it is right."""
    caps = [CAPS[f.mistake][criterion] for f in findings if criterion in CAPS[f.mistake]]
    return 0 if caps and all_fail else min(caps, default=2)
