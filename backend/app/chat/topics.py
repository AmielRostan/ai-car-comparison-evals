"""What a question asks for beyond the name of a single field.

Nothing that is asked may be dropped in silence: a broad word brings in the fields that belong to
it, a subject we hold nothing about is named as such, and an item of a list that nobody
recognizes is reported.

These patterns are not in vocabulary.py because the judge's measured accuracy belongs to that file.
"""

import re
from collections.abc import Sequence

from app.chat import vehicles
from app.chat import vocabulary as vocab
from app.chat.vocabulary import CatalogVariant

EQUIPMENT = "equipamiento"
# Broad subjects: name -> pattern on normalized text, and the fields that belong to it.
SUBJECTS: dict[str, tuple[str, tuple[str, ...]]] = {
    "capacidad": (
        r"\bcapacidad(?:es)?\b(?! medid)"
        r"(?! (?:del? )?(?:el |la )?(?:baul|maletero|carga|compartimento|tanque|remolque|arrastre))"
        r"|\bespacio",
        ("seats", "third_row", "luggage_capacity"),
    ),
    EQUIPMENT: (
        r"\bequipamiento|\bequipad[oa]s?\b|\baccesorios",
        ("transmission", "drivetrain", "third_row"),
    ),
    "prestaciones": (
        r"\bprestaciones|\bdesempeno|\bperformance|\brendimiento",
        ("horsepower", "torque", "acceleration_0_100", "top_speed"),
    ),
}
# More subjects without any field, besides those of vocabulary.OTHER_TOPICS.
NOT_HELD = {
    r"\bconfort|\bcomod[oai]": "confort",
    r"\bmultimedia|\bpantalla|\bconectividad|\btecnolog": "multimedia y tecnología",
    r"\bpeso\b|\bpesa\b": "peso",
    r"\btanque|\bautonomia": "tanque y autonomía",
    r"\bsuspension|\bfrenos?\b": "suspensión y frenos",
    r"\bneumatic|\bllantas|\brodado": "llantas y neumáticos",
    r"\bdespeje": "despeje del suelo",
    r"\bdiseno|\bcolor(?:es)?\b": "diseño y colores",
}
# "no compares capacidades ...", "no incluyas el consumo": not a request for that field.
EXCLUDED = re.compile(
    r"\bno (?:me )?(?:compares|incluyas|informes|quiero)\b[^.,;:?!]*"
    r"|\bignora(?:r|ndo)? (?:el|los) precios?\b"
)
# Answered by app/listings, not by a technical field.
ABOUT_LISTINGS = (
    r"\bprecio|\banos?\b|\bkilometr|\bavisos?\b|\banuncio|\busad[oa]|\bpresupuesto|\bopcion|\bantiguedad"
)
BUYING = frozenset({"precios", "recomendaciones de compra"})
TECHNICAL = r"\bficha|\bespecificacion|\bcaracteristicas|\bdatos tecnicos"
EVERY_PAIR = re.compile(
    r"\bde a (?:dos|pares)|\bpar (?:a|por) par|\bcada par\b|\bpor pares|\btodas las diferencias"
    r"|\bun[oa] (?:a|por) un[oa]\b"
)

_LIST = re.compile(
    r"\b(?:diferenci\w*|difieren|compar\w*)\b"
    r"(?:\s+de|[^.?!;:]*?\b(?:en|segun|respecto (?:a|de)|en cuanto a|sus?))\s+([^.?!;:]+)"
)
_SEPARATOR = re.compile(r",|\b(?:y|e|o|u|entre|con|contra|vs|versus|para|usando|segun)\b")
_FILLER = frozenset(
    """
    a al el la los las lo de del en su sus un una unos unas cada ambos ambas todo todos todas otro
    otros otras auto autos modelo modelos vehiculo vehiculos version versiones camioneta camionetas
    suv general total ellos ellas estos estas estas tres dos cuatro maxima maximo cuanto a por
    dato datos tecnico tecnicos tecnica tecnicas ficha fichas especificaciones caracteristicas
    """.split()
)
_VERB = re.compile(r"\s*(?:no|quiero|usa\w*|utiliza\w*|indica\w*|aclara\w*|deci\w*|solo|que|cual)\b")


def requested_text(text: str) -> str:
    """Normalized text without what the question asks to leave out."""
    return EXCLUDED.sub(" ", text)


def subjects_of(text: str) -> tuple[str, ...]:
    return tuple(name for name, (pattern, _) in SUBJECTS.items() if re.search(pattern, text))


def not_held(text: str) -> tuple[str, ...]:
    return tuple(
        name
        for pattern, name in (vocab.OTHER_TOPICS | NOT_HELD).items()
        if re.search(pattern, text)
    )


def has_unknown_item(text: str, known: Sequence[CatalogVariant]) -> bool:
    """Does a list such as "diferencias en potencia, X y torque" have an item we cannot read?

    Only tells that there is one. The words of a question are never repeated.
    """
    patterns = [
        *vocab.FIELD_PATTERNS.values(),
        *vocab.BROAD_PATTERNS,
        *vocab.OTHER_TOPICS,
        *NOT_HELD,
        *(pattern for pattern, _ in SUBJECTS.values()),
        r"\bconsum|\bgasta|\bcapacidad",
        ABOUT_LISTINGS,
        rf"\b(?:{vehicles.MAKES})\b",
        vehicles.TRIM.pattern,
        *(vocab.model_pattern(model) for model in {v.model for v in known}),
    ]
    for listed in _LIST.finditer(text):
        for item in _SEPARATOR.split(listed[1]):
            if _VERB.match(item) or any(re.search(pattern, item) for pattern in patterns):
                continue
            if any(len(w) > 3 and w not in _FILLER for w in re.findall(r"[^\W\d_]+", item)):
                return True
    return False
