"""How questions and answers in Argentine Spanish refer to fields, vehicles and values."""

import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass

from app.ingestion.normalize import NUMBER, parse_number

LABELS = {
    "horsepower": "potencia",
    "torque": "torque",
    "torque_rpm": "rango de torque máximo",
    "engine_name": "denominación del motor",
    "engine_displacement": "cilindrada",
    "engine_cylinders": "cantidad de cilindros",
    "fuel_type": "combustible",
    "transmission": "caja de cambios",
    "drivetrain": "tracción",
    "acceleration_0_100": "aceleración de 0 a 100 km/h",
    "top_speed": "velocidad máxima",
    "length": "largo",
    "width": "ancho",
    "height": "alto",
    "wheelbase": "distancia entre ejes",
    "seats": "cantidad de asientos",
    "third_row": "tercera fila de asientos",
    "luggage_capacity": "capacidad del baúl",
    "fuel_consumption_combined": "consumo en ciclo mixto",
    "fuel_consumption_urban": "consumo en ciclo urbano",
    "fuel_consumption_extra_urban": "consumo en ciclo extraurbano",
}

MASCULINE = ("torque", "rango", "combustible", "largo", "ancho", "alto", "consumo")

# Patterns run on normalized text: lower case, without accents.
FIELD_PATTERNS = {
    "horsepower": r"\bpotencia|\bpotente|\bcaballos|\bcv\b|\bhp\b",
    "torque": r"\btorque|\bpar motor|\bnm\b|\bkgfm\b",
    "torque_rpm": r"\brpm\b|\brevoluciones",
    "engine_name": r"\bdenominacion|\bnombre del motor",
    "engine_displacement": r"\bcilindrada|\bcm[³3]|\bcc\b",
    "engine_cylinders": r"\bcilindros",
    "fuel_type": r"\bcombustible|\bnafta|\bdiesel|\bgasoil|\bhibrid|\belectric",
    "transmission": r"\bcaja|\btransmision|\bcambios|\bmarchas|\bdsg\b|\btiptronic|\bautomatic|\bmanual",
    "drivetrain": r"\btraccion|\b4motion|\b4x[24]\b|\bawd\b",
    "acceleration_0_100": r"\baceler|\b0 ?(?:a|-) ?100\b|\brapid",
    "top_speed": r"\bvelocidad (?:maxima|punta|final)|\bvelocidad\b(?! de)",
    "length": r"\blargo|\blongitud",
    "width": r"\bancho",
    "height": r"\balto\b|\baltura",
    "wheelbase": r"\bentre ejes|\bbatalla",
    "seats": r"\basientos|\bplazas|\bpasajeros",
    "third_row": r"\btercera fila|\basientos|\bplazas|\bpasajeros",
    "luggage_capacity": r"\bbaul|\bmaletero|\bcompartimento de carga|\bcapacidad de carga",
    "fuel_consumption_combined": r"\bmixto|\bcombinado|\bpromedio",
    "fuel_consumption_urban": r"\burban|\bciudad",
    "fuel_consumption_extra_urban": r"\bextraurban|\bruta|\bautopista",
}
CONSUMPTION = tuple(key for key in LABELS if key.startswith("fuel_consumption"))
DIMENSIONS = ("length", "width", "height", "wheelbase")
# Broad words bring in several fields.
BROAD_PATTERNS = {
    r"\bmotor(?!\w)": (
        "engine_name", "engine_displacement", "engine_cylinders", "horsepower", "fuel_type",
    ),
    r"\bmedidas|\bdimensiones|\btamano|\bmide\b": DIMENSIONS,
}  # fmt: skip
EVERYTHING = r"\bcompar|\bdiferenci|\bficha|\bespecificacion|\bcaracteristicas|\bdatos|\bcontame"
COMPARISON = (
    r"\bcompar|\bdiferenci|\bmas\b|\bmenos\b|\bmayor|\bmenor|\bmism[oa]|\bigual|\bvs\b|\bversus"
    r"|\bcontra\b|\bcual(?:es)?\b"
)
# Topics people ask about that the technical sheets cannot answer.
OTHER_TOPICS = {
    r"\bprecio|\bcuesta|\bcuestan|\bvale\b|\bvalen\b|\busd\b|\bdolares|\bpesos\b": "precios",
    r"\bconfiab|\bfallas?\b|\bproblemas|\bopinion|\bduenos": "confiabilidad u opiniones de dueños",
    r"\bsegur|\bairbag|\blatin ncap": "seguridad",
    r"\bmantenimiento|\brepuestos|\bservice\b|\bgarantia": "mantenimiento",
    r"\bconviene|\brecomend|\bmejor\b|\bpeor\b": "recomendaciones de compra",
}


def normalize(text: str) -> str:
    """Lower case without accents. Keeps the length of ordinary composed text."""
    decomposed = unicodedata.normalize("NFD", unicodedata.normalize("NFC", text))
    return "".join(c for c in decomposed if not unicodedata.combining(c)).lower()


def format_number(value: float) -> str:
    """Argentine format: 1398 -> 1.398 and 9.5 -> 9,5."""
    return f"{value:,.10g}".translate(str.maketrans(",.", ".,"))


def the(label: str) -> str:
    return f"{'el' if label.startswith(MASCULINE) else 'la'} {label}"


def join_words(words: Iterable[str]) -> str:
    *head, last = words
    return f"{', '.join(head)} y {last}" if head else last


# --- Vehicles


@dataclass(frozen=True)
class CatalogVariant:
    id: int
    make: str
    model: str
    model_year: int
    trim: str

    @property
    def label(self) -> str:
        return f"{self.model} {self.trim} {self.model_year}"


@dataclass(frozen=True)
class Mention:
    """A place in a text that names one trim, or a whole model if no trim is given."""

    position: int
    model: str
    trim: str | None
    variant_ids: frozenset[int]  # empty if we hold no such trim


def describe_variants(variants: Iterable[CatalogVariant]) -> str:
    """For example: Tiguan Allspace 2018 (Comfortline y Highline)."""
    variants = list(variants)
    if len(variants) == 1:
        return variants[0].label
    models: dict[tuple[str, int], list[str]] = {}
    for variant in variants:
        models.setdefault((variant.model, variant.model_year), []).append(variant.trim)
    return join_words(
        f"{model} {year} ({join_words(trims)})" for (model, year), trims in models.items()
    )


def model_pattern(model: str) -> str:
    first, *rest = normalize(model).split()
    return rf"\b{re.escape(first)}\b" + "".join(rf"(?:\s+{re.escape(w)}\b)?" for w in rest)


TRIM_WORDS = r"\b(trendline|comfortline|highline)(?:\s+(at|bi[\s-]?tono)\b)?|\b(bi[\s-]?tono)\b"
# "el Highline del Taos" and "Taos 2023 (Highline"
OF_MODEL = re.compile(r"\s+(?:del?|de la)\s+(?:nuev[oa]\s+)?(?:vw\s+|volkswagen\s+)?")
RIGHT_AFTER_MODEL = re.compile(r"\s*(?:(?:19|20)\d\d)?\s*\(?\s*")


def _find_models(text: str, catalog: Iterable[CatalogVariant]) -> list[tuple[int, int, str]]:
    return sorted(
        (match.start(), match.end(), model)
        for model in dict.fromkeys(v.model for v in catalog)
        for match in re.finditer(model_pattern(model), text)
    )


def _trim_key(text: str) -> str:
    """'Highline' means 'Highline AT', but never the separate 'Highline Bi Tono'."""
    words = re.sub(r"bi[\s-]?tono", "bi tono", normalize(text))
    return "highline bi tono" if words == "bi tono" else words.removesuffix(" at")


def find_mentions(text: str, catalog: Iterable[CatalogVariant]) -> list[Mention]:
    """Find vehicles in normalized text and attach each trim to its model.

    A trim written next to a model that lacks it stays attached to it, as a vehicle we
    do not hold. It is never moved to another model that happens to have that trim.
    """
    catalog = list(catalog)
    models = _find_models(text, catalog)
    mentions: list[Mention] = []
    with_trim: set[int] = set()

    def ids(model: str, key: str) -> frozenset[int]:
        return frozenset(v.id for v in catalog if v.model == model and _trim_key(v.trim) == key)

    for match in re.finditer(TRIM_WORDS, text):
        key = _trim_key(match[0])
        attached = [m for m in models if OF_MODEL.fullmatch(text, match.end(), m[0])] or [
            m for m in models if RIGHT_AFTER_MODEL.fullmatch(text, m[1], match.start())
        ]
        before = [m for m in reversed(models) if m[1] <= match.start()]
        after = [m for m in models if m[0] >= match.end()]
        nearest = next(iter(attached or [m for m in before + after if ids(m[2], key)]), None)
        if nearest:
            with_trim.add(nearest[0])
            names = [nearest[2]]
        else:
            names = [m for m in dict.fromkeys(v.model for v in catalog) if ids(m, key)]
        mentions += [Mention(match.start(), name, key, ids(name, key)) for name in names]
        if not names:
            mentions.append(Mention(match.start(), "", key, frozenset()))
    has_trim = {mention.model for mention in mentions}
    mentions += [
        Mention(start, model, None, frozenset(v.id for v in catalog if v.model == model))
        for start, _, model in models
        # "el Tiguan 2018: el Trendline ..." names the model only as a heading.
        if start not in with_trim and model not in has_trim
    ]
    return sorted(mentions, key=lambda mention: mention.position)


def find_years(text: str, catalog: Iterable[CatalogVariant]) -> list[tuple[int, str | None]]:
    """Years in normalized text with the model each one follows."""
    models = [(start, model) for start, _, model in _find_models(text, catalog)]
    years = []
    for match in re.finditer(r"(?<![\d.,])(?:19|20)\d\d(?![\d.,]\d|\d)(?!\s*(?:mm|rpm|cm|nm))", text):
        before = [model for position, model in models if position < match.start()]
        after = [model for position, model in models if position > match.start()]
        years.append((int(match[0]), before[-1] if before else after[0] if after else None))
    return years


# --- Values

UNITS = {
    r"l(?:itros)?\s?(?:/|cada)\s?100(?:\s?km)?": "L/100km",
    r"km/h|kilometros por hora": "km/h",
    r"cm[³3]|cc\b|centimetros cubicos": "cm³",
    r"kgfm\b": "kgfm",
    r"nm\b|newton": "Nm",
    r"cv\b|caballos": "CV",
    r"hp\b|kw\b": "other",
    r"rpm\b|revoluciones": "rpm",
    r"mm\b|milimetros": "mm",
    r"cm\b|m\b|metros": "other",
    r"segundos|seg\b|s\b": "s",
    r"litros|l\b": "l",
    r"velocidades|marchas|cambios": "speeds",
    r"cilindros": "cylinders",
    r"asientos|plazas|pasajeros": "seats",
}
NUMBER_WORDS = {
    word: number
    for number, word in enumerate(
        ("dos", "tres", "cuatro", "cinco", "seis", "siete", "ocho", "nueve", "diez"), start=2
    )
}
# Words that state a value. Those no evidence contains are refused wherever they appear.
TERMS = {
    r"(?<![.,])\b\d+ tsi\b": None,  # kept literally
    r"\bt(?:f?si|di)\b": "engine family",
    r"\bdsg\b": "dsg",
    r"\btiptronic\b": "tiptronic",
    r"\bcvt\b|\bmanual\b": "other gearbox",
    r"\bnafta\b|\bnafter[oa]\b": "nafta",
    r"\bdiesel\b|\bgasoil\b|\bhibrid\w+|\belectric\w+|\bgnc\b": "other fuel",
    r"\btraccion integral(?: 4motion)?|\b4motion\b|\b4x4\b|\bawd\b": "4motion",
    r"\btraccion (?:delantera|trasera|simple)|\b4x2\b": "other drivetrain",
    r"\btercera fila": "third row",
}
NEGATION = re.compile(r"\b(?:sin|no|ni|tampoco|carece)\b[^.;:]{0,40}$")
NOT_VALUES = re.compile(r"\b(?:de )?0 ?(?:a|-) ?100(?: ?km/h)?")


@dataclass(frozen=True)
class Token:
    """A value stated in a text: a number with an optional unit, or a term."""

    position: int
    number: float | None = None
    unit: str | None = None
    term: str | None = None

    def matches(self, other: "Token") -> bool:
        if self.term or other.term:
            return self.term == other.term
        same_unit = self.unit is None or other.unit is None or self.unit == other.unit
        return self.number == other.number and same_unit


def _blank(text: str, start: int, end: int) -> str:
    return text[:start] + " " * (end - start) + text[end:]


def find_tokens(text: str) -> list[Token]:
    """Every value stated in normalized text, except model years."""
    tokens = []
    for match in list(NOT_VALUES.finditer(text)):
        text = _blank(text, *match.span())
    for pattern, name in TERMS.items():
        for match in list(re.finditer(pattern, text)):
            term = name or match[0]
            if term in ("4motion", "third row") and NEGATION.search(text[: match.start()]):
                term = f"no {term}"
            tokens.append(Token(match.start(), term=term))
            text = _blank(text, *match.span())
    any_unit = "|".join(f"(?P<u{i}>{pattern})" for i, pattern in enumerate(UNITS))
    names = list(UNITS.values())

    def unit_at(end: int) -> str | None:
        found = re.match(rf"\s*(?:{any_unit})", text[end:])
        return names[int(found.lastgroup[1:])] if found and found.lastgroup else None

    for match in re.finditer(rf"(?<![\w.,]){NUMBER}(?!\d)", text):
        unit = unit_at(match.end())
        if unit is None and re.fullmatch(r"(?:19|20)\d\d", match[0]):
            continue
        tokens.append(Token(match.start(), number=parse_number(match[0]), unit=unit))
    for match in re.finditer(rf"\b(?:{'|'.join(NUMBER_WORDS)})\b", text):
        if unit := unit_at(match.end()):
            tokens.append(Token(match.start(), number=float(NUMBER_WORDS[match[0]]), unit=unit))
    return sorted(tokens, key=lambda token: token.position)
