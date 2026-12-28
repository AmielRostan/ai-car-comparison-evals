"""Deterministic checks of what the model wrote. Anything doubtful is refused.

Each statement must state only values found in the facts it cites, give each value
to the right vehicle and field, and make no comparison or judgment of its own.
It may use only the words that such a sentence needs.
"""

import re
from collections.abc import Callable, Hashable, Iterable

from pydantic import BaseModel, ConfigDict, ValidationError

from app.chat import vehicles
from app.chat import vocabulary as vocab
from app.chat.retrieval import Retrieval
from app.chat.vocabulary import Token
from app.schemas.chat import Evidence


class ModelStatement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    text: str
    evidence_ids: list[str]


class ModelReply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    statements: list[ModelStatement]


JUDGMENTS = re.compile(
    r"\bmas\b|\bmenos\b|\bmayor|\bmenor|\bmejor|\bpeor|\bsuper(?:a|ior)|\binferior|\bigual|\bmism[oa]"
    r"|\bdiferenci|\brapid|\bpotente|\bcorrect|\bciert|\bverdad|\bfals|\bconfiab|\bsegur[oa]"
    r"|\beconomic|\bcomod|\bexcelente|\bideal|\brecomend|\bconviene|\bprecio|\busd\b|\$"
    r"|\bcasi\b|\baproximad|\balrededor|\bcerca de|\bunos\b"
    r"|^\s*(?:si|no)\s*[,.:;]"
)
UNKNOWN_WORDS = "usa palabras ajenas a los datos"
NEGATIONS = re.compile(r"\b(?:no|sin|ni|tampoco|nunca|carecen?)\b")
NOT_SPANISH = re.compile(r"\b(?:the|has|have|with|and|is|are|its|tem|com|uma|possui)\b|[^\x00-\u024f\u2010-\u2026³]")
# Values must be written in digits, where they can be checked.
SPELLED_NUMBERS = re.compile(
    r"\b(?:once|doce|trece|catorce|quince|dieci\w+|veint\w+|(?:tre|cuare|cincue|sese|sete|oche"
    r"|nove)i?nta|cien(?:to|tos)?|(?:dos|tres|cuatro|seis|ocho)cient[oa]s|quinient[oa]s"
    r"|setecient[oa]s|novecient[oa]s|mil(?:es)?)\b"
)
FIELD_FAMILIES = {
    **{key: vocab.DIMENSIONS for key in vocab.DIMENSIONS},
    **{key: vocab.CONSUMPTION for key in vocab.CONSUMPTION},
}
FIELD_WORDS = {
    **{key: vocab.FIELD_PATTERNS[key] for key in FIELD_FAMILIES},
    "length": r"\blargo|\blongitud",
}

# Every word a sentence about these fields needs. A closed list also stops what nobody foresaw:
# links, advertising, made-up sources, equipment, copied instructions.
SENTENCE_WORDS = frozenset(
    """
    a al ambas ambos cada como con cuenta de del desde e el en entre es esta este hasta la las lo
    los ni no o para por que se sin son su sus tambien tanto tiene tienen tipo un una y
    acelera aceleran acelerar alcanza alcanzan consume consumen corresponde da dispone disponen
    disponible entrega entregan equipa equipado equipada incluye lleva llevan mide miden ofrece
    ofrecen posee poseen tarda tardan trae traen usa usan utiliza utilizan viene vienen
    auto autos modelo modelos vehiculo vehiculos version versiones volkswagen vw
    aceleracion altura ancho anchura baul caja cambios capacidad ciclo cilindrada cilindros ciudad
    combustible consumo denominacion distancia ejes extraurbano fila largo longitud maletero marchas
    maxima maximo mixto motor plazas asientos potencia rango revoluciones ruta segundos tercera
    torque traccion urbano velocidad velocidades alto cantidad litros milimetros kilometros hora
    cero dos tres cuatro cinco seis siete ocho nueve diez
    cv nm km h mm cm cm³ l s rpm kgfm
    """.split()
)


def unknown_words(text: str, allowed: Iterable[str]) -> list[str]:
    """Words of a normalized sentence that are neither ordinary nor in the `allowed` texts."""
    known = SENTENCE_WORDS.union(*(_words(vocab.normalize(source)) for source in allowed))
    return [word for word in dict.fromkeys(_words(text)) if word not in known]


def _words(text: str) -> list[str]:
    return re.findall(r"[^\W\d_]+³?", text)


def tokens_of(item: Evidence) -> list[Token]:
    return [t for claim in item.claims for t in vocab.find_tokens(vocab.normalize(claim.value))]


def _consistent(
    tokens: list[Token],
    mentions: list[tuple[int, frozenset[Hashable]]],
    supported: Callable[[Token, frozenset[Hashable]], bool],
) -> bool:
    """Can every value be paired with the names before it, or every one with those after it?

    "El A tiene 150 CV y el B, 220 CV" reads one way and "150 CV el A y 220 CV el B" the
    other. A sentence that fits neither reading has swapped or unclear values.
    """

    def reads(ordered_tokens: list[Token], ordered: list[tuple[int, frozenset]], sign: int) -> bool:
        group: frozenset = frozenset()
        waiting = list(ordered)
        for token in ordered_tokens:
            fresh: frozenset = frozenset()
            while waiting and sign * waiting[0][0] < sign * token.position:
                fresh |= waiting.pop(0)[1]
            group = fresh or group
            if not group or not supported(token, group):
                return False
        return True

    return reads(tokens, mentions, 1) or reads(tokens[::-1], mentions[::-1], -1)


def _without_conditions(text: str, cited: list[Evidence]) -> tuple[str, list[str]]:
    """Require each measurement condition right after its value, then take it out of the text.

    What is left is checked as usual, so "sin espejos" is not read as a denial.
    """
    problems, spans = [], []
    for claim in (claim for item in cited for claim in item.claims if claim.condition):
        condition = re.escape(vocab.normalize(claim.condition))
        value = re.escape(vocab.normalize(claim.value))
        # No digit in between: the condition must not belong to another value.
        found = re.search(rf"{value}[^\d;]{{0,40}}?({condition})", text)
        if found:
            spans.append(found.span(1))
        else:
            problems.append(f"omite la condición de medición de {claim.value} ({claim.condition})")
    for start, end in spans:
        text = text[:start] + " " * (end - start) + text[end:]
    return text, problems


def check_statement(
    statement: ModelStatement, retrieval: Retrieval, closed_vocabulary: bool = True
) -> list[str]:
    facts = {item.id: item for item in retrieval.of_kind("fact")}
    known = {item.id for item in retrieval.evidence}
    if unknown := [i for i in statement.evidence_ids if i not in known]:
        shown = [i if re.fullmatch(r"E\d{1,3}", i) else "(identificador inválido)" for i in unknown]
        return [f"cita evidencia que no existe: {', '.join(shown)}"]
    if unproven := [i for i in statement.evidence_ids if i not in facts]:
        return [f"presenta como hecho evidencia sin verificar: {', '.join(unproven)}"]
    if not statement.evidence_ids:
        return ["no cita evidencia"]

    cited = [facts[i] for i in dict.fromkeys(statement.evidence_ids)]
    text, problems = _without_conditions(vehicles.canonical(statement.text), cited)
    if NOT_SPANISH.search(text):
        problems.append("no está escrita solo en español")
    if found := JUDGMENTS.search(text):
        problems.append(f"compara, opina o juzga ({found[0].strip()!r})")
    if found := SPELLED_NUMBERS.search(text):
        problems.append(f"escribe un número con letras ({found[0]!r})")
    allowed = [item.label for item in cited] + [c.value for item in cited for c in item.claims]
    allowed += [f"{v.make} {v.label}" for v in retrieval.catalog]
    if closed_vocabulary and (extra := unknown_words(text, allowed)):
        problems.append(f"{UNKNOWN_WORDS}: {', '.join(extra[:3])}")
    support = {item.id: tokens_of(item) for item in cited}
    tokens = vocab.find_tokens(vehicles.blank_trims(text, retrieval.catalog))

    def backing(token: Token) -> list[Evidence]:
        return [item for item in cited if any(token.matches(t) for t in support[item.id])]

    for token in tokens:
        if not backing(token):
            shown = token.term or f"{vocab.format_number(token.number)} {token.unit or ''}".strip()
            problems.append(f"afirma un valor que no está en la evidencia citada: {shown}")
    for item in cited:
        given = (
            all(any(t.matches(token) for token in tokens) for t in support[item.id][:1])
            if support[item.id]
            else vocab.normalize(item.claims[0].value) in text  # such as "automática"
        )
        if not given:
            problems.append(f"cita {item.id} pero no da su valor ({item.claims[0].value})")
    # Only an absence the source itself states, such as "sin 4MOTION", may be negated.
    absences = sum(1 for token in tokens if (token.term or "").startswith("no "))
    if len(NEGATIONS.findall(text)) > absences:
        problems.append("niega algo que la evidencia no niega")
    if problems:
        return problems

    models = {v.id: (v.model, v.model_year) for v in retrieval.catalog}
    asked = retrieval.variants(retrieval.request.variant_ids)
    # "el Highline" alone means the one asked about; next to a model, any that we hold.
    names_model = bool(vehicles.find_models(text, retrieval.catalog))
    mentions = vehicles.find_mentions(
        text, retrieval.catalog if names_model else asked, trim_alone=not names_model
    )
    if any(not mention.variant_ids for mention in mentions):
        problems.append("nombra una versión que no existe en la evidencia")
    for year, model in vocab.find_years(text, retrieval.catalog):
        if year not in {v.model_year for v in retrieval.catalog if model in (None, v.model)}:
            problems.append(f"nombra un año sin evidencia: {year}")

    def covers(item: Evidence) -> set[int]:
        # A source that names no trim speaks about the model of that year as a whole.
        if item.claims[0].names_no_trim:
            return {i for i, model in models.items() if model == models[item.variant_ids[0]]}
        return set(item.variant_ids)

    if mentions:
        fits = _consistent(
            tokens,
            [(m.position, m.variant_ids) for m in mentions],
            lambda token, ids: ids <= set().union(*(covers(item) for item in backing(token))),
        )
    else:
        wanted = set(retrieval.request.variant_ids)
        fits = all(wanted <= set().union(*(covers(i) for i in backing(t))) for t in tokens)
    # A value without a number or known term cannot be paired, so it must hold for every vehicle.
    named = set().union(*(m.variant_ids for m in mentions)) or set(retrieval.request.variant_ids)
    fits = fits and all(named <= covers(item) for item in cited if not support[item.id])
    if not fits:
        problems.append("no queda claro a qué versión corresponde cada valor, o está mal asignado")

    # Lengths and consumption figures share units, so the field must be named correctly too.
    ambiguous = [t for t in tokens if any(i.spec_key in FIELD_FAMILIES for i in backing(t))]
    words = sorted(
        (match.start(), frozenset({key}))
        for key, pattern in FIELD_WORDS.items()
        for match in re.finditer(pattern, text)
    )
    if ambiguous and not _consistent(
        ambiguous, words, lambda token, keys: keys <= {i.spec_key for i in backing(token)}
    ):
        problems.append("no nombra bien a qué medida o ciclo corresponde cada valor")
    return problems


def check_reply(
    raw: str, retrieval: Retrieval, closed_vocabulary: bool = True
) -> tuple[list[ModelStatement], list[str]]:
    """Return the statements that passed, and every problem found in the others."""
    try:
        statements = ModelReply.model_validate_json(raw).statements
    except ValidationError:
        return [], ["la respuesta no tiene el formato JSON pedido"]
    if not statements:
        return [], ["no hay ninguna oración"]
    accepted, problems = [], []
    for statement in statements:
        if found := check_statement(statement, retrieval, closed_vocabulary):
            problems += [f"«{statement.text[:200]}»: {problem}" for problem in found]
        else:
            accepted.append(statement)
    return accepted, problems
