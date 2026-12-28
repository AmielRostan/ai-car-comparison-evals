"""Which exact vehicles a text names.

A trim name never picks a car by itself: Highline, SEL or LTZ exist in several models. A trim
counts only next to a model, and a model we know but do not cover keeps its trim, so "Passat
Highline" can never become the Highline of another car.

vocabulary.py has an earlier version of `find_mentions`. It stays as it is because the judge's
measured accuracy belongs to that exact file.
"""

import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from app.chat import vocabulary as vocab
from app.chat.vocabulary import CatalogVariant, Mention

# Trim names seen in the Argentine market. Only used to notice that a trim was named: whether we
# hold it is decided by the catalog.
TRIMS = (
    r"trendline|comfortline|highline|bi[\s-]?tono|ltz|premier|sel|titanium|trend|lx|exl|ext|tx|vx"
    r"|limited|(?:(?<!\d )|(?<=\b20\d\d ))l[st]"  # but "498 lt" is a volume
)
DETAILS = r"at|mt|cvt|awd|fwd|[24]wd|4x[24]|v6|bi[\s-]?tono|\d\.\d[a-z]?"
TRIM = re.compile(rf"\b(?:{TRIMS})(?:\s+(?:{DETAILS}))*\b")
SAME_MEANING = {"4x4": "awd", "4wd": "awd", "4x2": "fwd", "2wd": "fwd"}
MAKES = "vw|volkswagen|honda|ford|toyota|chevrolet"
OF_MODEL = re.compile(rf"\s+(?:del?|de la)\s+(?:nuev[oa]\s+)?(?:(?:{MAKES})\s+)?")
SAME_PHRASE = re.compile(r"(?!.*\b(?:y|o|u|e|con|vs|versus|contra|que)\b)[^,;:?¿]{0,20}")


@dataclass(frozen=True)
class Named:
    """A model found in a text. One that we do not cover has no variants."""

    start: int
    end: int
    model: str


def canonical(text: str) -> str:
    """Normalized text with the usual spellings of a model name made one."""
    text = re.sub(r"\bcr[\s-]?v\b", "cr-v", vocab.normalize(text))
    return re.sub(r"\brav[\s-]?4\b", "rav4", text)


def not_covered(make: str, model: str) -> CatalogVariant:
    """Stands for a model we know by name only. Its id matches no record."""
    return CatalogVariant(id=0, make=make, model=model, model_year=0, trim="")


def tell_apart(
    variants: Sequence[CatalogVariant], details: Sequence[str]
) -> tuple[CatalogVariant, ...]:
    """Add engine and gearbox where model, year and trim are not enough to name one variant."""
    names = Counter((v.model, v.model_year, v.trim) for v in variants)
    return tuple(
        replace(v, trim=f"{v.trim} [{detail}]") if names[v.model, v.model_year, v.trim] > 1 else v
        for v, detail in zip(variants, details, strict=True)
    )


def _words(trim: str) -> frozenset[str]:
    text = re.sub(r"bi[\s-]?tono", "bitono", vocab.normalize(trim).split(" [")[0])
    return frozenset(SAME_MEANING.get(word, word) for word in text.split())


def match_trim(stated: str, variants: Iterable[CatalogVariant]) -> frozenset[int]:
    """The variants of one model that the stated trim can mean.

    The whole name wins: "SEL" is not "SEL AWD", and "Highline" is not "Highline Bi Tono". A
    shortened name such as "LTZ" for "LTZ 2.2D AWD AT" is accepted if nothing in it disagrees.
    """
    wanted = _words(stated)
    others = {"at": "mt", "mt": "at"}
    fitting = {
        v.id: _words(v.trim)
        for v in variants
        if not any(others.get(word) in _words(v.trim) for word in wanted)
    }
    wanted -= {"at"}  # often left out, as in "Taos Highline"
    exact = frozenset(i for i, words in fitting.items() if words - {"at"} == wanted)
    return exact or frozenset(i for i, words in fitting.items() if wanted <= words)


def show_trim(stated: str) -> str:
    text = re.sub(r"\bbi[\s-]?tono\b", "bi tono", stated)
    return " ".join(
        word.title() if word == "bi" or (len(word) > 3 and word.isalpha()) else word.upper()
        for word in text.split()
    )


def blank_trims(text: str, catalog: Iterable[CatalogVariant]) -> str:
    """Hide full trim names, whose digits and 'AWD' are part of a name and not a stated value."""
    for trim in sorted({vocab.normalize(v.trim) for v in catalog if v.trim}, key=len, reverse=True):
        text = re.sub(rf"\b{re.escape(trim)}(?!\w)", lambda m: " " * len(m[0]), text)
    return text


def find_models(text: str, catalog: Iterable[CatalogVariant]) -> list[Named]:
    return sorted(
        (
            Named(match.start(), match.end(), model)
            for model in dict.fromkeys(v.model for v in catalog)
            for match in re.finditer(vocab.model_pattern(model), text)
        ),
        key=lambda named: named.start,
    )


def find_mentions(
    text: str,
    catalog: Sequence[CatalogVariant],
    uncovered: Sequence[CatalogVariant] = (),
    *,
    trim_alone: bool = False,
) -> list[Mention]:
    """Find vehicles in canonical text. A mention without variants is one we do not hold.

    A trim without a model gives a mention with an empty model. `trim_alone` accepts it instead,
    for texts whose possible vehicles (`catalog`) were already fixed by exact id.
    """
    known = (*catalog, *uncovered)
    models = find_models(text, known)
    years: dict[str | None, set[int]] = {}
    for year, model in vocab.find_years(text, known):
        years.setdefault(model, set()).add(year)

    def held(model: str) -> list[CatalogVariant]:
        """Variants of the model, only of the years named for it if we have any of them."""
        own = [v for v in catalog if v.model == model]
        return [v for v in own if v.model_year in years.get(model, ())] or own

    def owner(start: int, end: int, trim: str) -> Named | None:
        """The model a trim is written with."""
        before = [m for m in reversed(models) if m.end <= start]
        after = [m for m in models if m.start >= end]
        for model in after:
            if OF_MODEL.fullmatch(text, end, model.start):
                return model
        if before and SAME_PHRASE.fullmatch(text, before[0].end, start):
            return before[0]
        # "el Tiguan Trendline y el Highline": the nearest model that has it, but never one
        # beyond a model whose trims we do not know.
        for side in (before, after):
            for model in side:
                own = held(model.model)
                if not own:
                    return None
                if match_trim(trim, own):
                    return model
        return None

    mentions: list[Mention] = []
    with_trim: set[int] = set()
    for match in TRIM.finditer(text):
        trim = match[0]
        if model := owner(match.start(), match.end(), trim):
            with_trim.add(model.start)
            names = [model.model]
        elif trim_alone:
            names = [m for m in dict.fromkeys(v.model for v in catalog) if match_trim(trim, held(m))]
        else:
            names = []
        mentions += [
            Mention(match.start(), name, trim, match_trim(trim, held(name))) for name in names
        ] or [Mention(match.start(), "", trim, frozenset())]
    has_trim = {mention.model for mention in mentions}
    mentions += [
        Mention(m.start, m.model, None, frozenset(v.id for v in held(m.model)))
        for m in models
        # "el Tiguan 2018: el Trendline ..." names the model only as a heading.
        if m.start not in with_trim and m.model not in has_trim
    ]
    return sorted(mentions, key=lambda mention: mention.position)
