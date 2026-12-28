"""Comparison of three or more vehicles: a table and a short conclusion for each field.

Written by the server from verified evidence. The model takes no part: every fact is already a
cell, so its sentences could only repeat them, leave some out or get them wrong.
"""

from dataclasses import dataclass

from app.chat import topics
from app.chat import vocabulary as vocab
from app.chat.checks import tokens_of
from app.chat.notes import KGFM_ROUNDING_NM, Note, capital, comparisons, not_comparable, value_of
from app.chat.retrieval import Retrieval
from app.chat.vocabulary import CatalogVariant
from app.schemas.chat import Evidence, EvidenceKind

MIN_COLUMNS = 3
MAX_CONCLUSIONS = 8  # with more fields than this, only the headline ones get a sentence
HEADLINES = {
    "horsepower", "torque", "acceleration_0_100", "length", "luggage_capacity",
    "fuel_consumption_combined",
}  # fmt: skip
LOWER_IS_BETTER = {"acceleration_0_100", *vocab.CONSUMPTION}
NOT_A_RANKING = (
    "Potencia y torque son datos distintos: tener más torque no implica, por sí solo, acelerar "
    "más rápido ni ser un vehículo superior."
)


@dataclass(frozen=True)
class Cell:
    kind: EvidenceKind
    items: tuple[Evidence, ...] = ()

    @property
    def text(self) -> str | None:
        return " / ".join(dict.fromkeys(value_of(i) for i in self.items)) or None


@dataclass(frozen=True)
class Table:
    columns: tuple[tuple[CatalogVariant, ...], ...]
    rows: tuple[tuple[str, tuple[Cell, ...]], ...]  # field and one cell for each column


def _cell(retrieval: Retrieval, key: str, variant_id: int) -> Cell:
    found = [i for i in retrieval.evidence if i.spec_key == key and variant_id in i.variant_ids]
    facts = tuple(i for i in found if i.kind == "fact")
    return Cell("fact", facts) if facts else Cell(found[0].kind if found else "missing")


def build_table(retrieval: Retrieval) -> Table | None:
    """None if fewer than three vehicles differ, which sentences explain just as well.

    Trims of one model and year share a column while every cell shown is the same.
    """
    request = retrieval.request
    if not request.compares:
        return None
    keys = [k for k in request.spec_keys if any(i.spec_key == k for i in retrieval.of_kind("fact"))]
    by_id = {v.id: v for v in retrieval.variants(request.variant_ids)}
    columns: dict[tuple, list[CatalogVariant]] = {}
    cells: dict[int, tuple[Cell, ...]] = {}
    for variant in (by_id[i] for i in request.in_order):
        cells[variant.id] = tuple(_cell(retrieval, key, variant.id) for key in keys)
        shown = tuple((c.kind, c.text) for c in cells[variant.id])
        name = (variant.make, variant.model, variant.model_year)
        columns.setdefault((*name, shown), []).append(variant)
    if not keys or len(columns) < MIN_COLUMNS:
        return None

    def merged(row: int, column: list[CatalogVariant]) -> Cell:
        """Trims with equal values can come from different sources: cite them all."""
        parts = [cells[v.id][row] for v in column]
        items = {i.id: i for part in parts for i in part.items}
        return Cell(parts[0].kind, tuple(items.values()))

    return Table(
        tuple(tuple(column) for column in columns.values()),
        tuple(
            (key, tuple(merged(row, column) for column in columns.values()))
            for row, key in enumerate(keys)
        ),
    )


def conclusions(retrieval: Retrieval, table: Table, every_pair: bool = False) -> list[Note]:
    """What the table shows, said once for each field instead of once for each pair."""
    notes: list[Note] = []
    ranked: set[str] = set()
    alone: dict[tuple[int, ...], list[tuple[str, Evidence]]] = {}
    for key, cells in table.rows:
        items = tuple({i.id: i for cell in cells for i in cell.items}.values())
        filled = [n for n, cell in enumerate(cells) if cell.items]
        if len(filled) == 1:
            ids = tuple(v.id for v in table.columns[filled[0]])
            alone.setdefault(ids, []).append((key, items[0]))
            continue
        pairs = comparisons(retrieval, (key,)) if every_pair and len(items) <= 4 else []
        if pairs:
            notes += pairs
            continue
        note, is_ranking = _conclusion(retrieval, key, items, complete=len(filled) == len(cells))
        brief = len(table.rows) <= MAX_CONCLUSIONS or key in HEADLINES
        # That two values cannot be compared is always said.
        if note and (brief or not is_ranking):
            notes.append(note)
        if note and is_ranking:
            ranked.add(key)
    if {"horsepower", "torque"} <= ranked:
        notes.append(Note(NOT_A_RANKING))
    for ids, found in alone.items():
        labels = vocab.join_words(vocab.LABELS[key] for key, _ in found)
        notes.append(
            Note(
                f"Sin comparación posible: {labels}. Solo hay datos verificados de "
                f"{vocab.describe_variants(retrieval.variants(ids))}.",
                tuple(item for _, item in found),
            )
        )
    return notes


def _conclusion(
    retrieval: Retrieval, key: str, items: tuple[Evidence, ...], complete: bool
) -> tuple[Note | None, bool]:
    """The sentence for one field, and whether it ranks the vehicles."""
    values = [tokens_of(item)[:1] for item in items]
    if key == "torque_rpm" or any(not v or v[0].number is None for v in values):
        return None, False  # words, such as a gearbox, are only shown in the table
    conditions = {i.claims[0].condition for i in items}
    if len(conditions) > 1:
        return not_comparable(retrieval, *items), False
    by_number: dict[float, list[Evidence]] = {}
    for value, item in zip(values, items, strict=True):
        by_number.setdefault(value[0].number, []).append(item)
    seen = [v for found in by_number.values() for v in {v for i in found for v in i.variant_ids}]
    if len(seen) > len(set(seen)):
        return None, False  # two verified values for one vehicle: the table shows both

    def shown(number: float) -> str:
        return by_number[number][0].claims[0].value.split(" (")[0]

    def names(*numbers: float) -> str:
        ids = [v for n in numbers for i in by_number[n] for v in i.variant_ids]
        return vocab.describe_variants(retrieval.variants(ids))

    def listed(numbers: list[float]) -> str:
        return vocab.join_words(f"{shown(n)} en {names(n)}" for n in numbers)

    [condition] = conditions
    label = capital(vocab.LABELS[key]) + (f" ({condition})" if condition else "")
    scope = "" if complete else ", entre los que tienen dato verificado,"
    order = sorted(by_number, reverse=key not in LOWER_IS_BETTER)
    if len(order) == 1:
        text = f"{label}: mismo valor, {shown(order[0])}, en {names(order[0])}."
        return Note(text, items), True
    converted = any("kgfm" in i.claims[0].value for i in items)
    top = [n for n in order if converted and abs(n - order[0]) <= KGFM_ROUNDING_NM] or order[:1]
    if len(top) > 1:
        text = (
            f"{label}: el valor más alto{scope} es prácticamente el mismo en varios: {listed(top)}. "
            "Esa diferencia se debe al redondeo de kgfm a Nm."
        )
    else:
        extreme = "bajo" if key in LOWER_IS_BETTER else "alto"
        text = f"{label}: el valor más {extreme}{scope} es {shown(top[0])}, en {names(top[0])}."
    if rest := order[len(top) :]:
        text += f" Después: {listed(rest)}."
    if key == "acceleration_0_100":
        text += " Un tiempo menor significa que acelera más rápido."
    return Note(text, items), True


def wants_every_pair(question: str) -> bool:
    return bool(topics.EVERY_PAIR.search(vocab.normalize(question)))
