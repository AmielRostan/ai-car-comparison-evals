"""Turn printed cells into values. Anything unexpected raises instead of guessing."""

import re
from collections.abc import Callable
from dataclasses import dataclass

NM_PER_KGFM = 9.80665  # standard gravity, exact by definition

# Argentine format: dot for thousands, comma for decimals.
NUMBER = r"(?:\d{1,3}(?:\.\d{3})+|\d+)(?:,\d+)?"


@dataclass(frozen=True)
class Value:
    """`original_*` is what the document prints; the rest is normalized."""

    original_text: str
    original_unit: str | None = None
    number: float | None = None
    text: str | None = None
    unit: str | None = None


Parser = Callable[[str], Value]


def parse_number(raw: str) -> float:
    if not re.fullmatch(NUMBER, raw):
        raise ValueError(f"not a number in Argentine format: {raw!r}")
    return float(raw.replace(".", "").replace(",", "."))


def quantity(original_unit: str | None, unit: str) -> Parser:
    """A number whose printed unit already is the normalized one."""
    return lambda raw: Value(raw, original_unit, number=parse_number(raw), unit=unit)


def text(raw: str) -> Value:
    if not raw:
        raise ValueError("empty cell")
    return Value(raw, text=raw)


def cylinders(raw: str) -> Value:
    return Value(raw, number=parse_number(raw.removesuffix(" cilindros")), unit="cylinders")


def fuel(raw: str) -> Value:
    return Value(raw, text={"Nafta": "petrol"}[raw])


RPM_RANGE = rf"{NUMBER} ?- ?{NUMBER}"


def _torque_parts(raw: str) -> tuple[str, str, str]:
    """Return torque, its unit and the rpm range, all as printed."""
    if m := re.fullmatch(rf"({NUMBER}) / ({RPM_RANGE})", raw):
        return m[1], "kgfm", m[2]
    if m := re.fullmatch(rf"({NUMBER}) Nm a ({RPM_RANGE}) rpm", raw):
        return m[1], "Nm", m[2]
    raise ValueError(f"unrecognised torque: {raw!r}")


def torque(raw: str) -> Value:
    printed, unit, _ = _torque_parts(raw)
    factor = NM_PER_KGFM if unit == "kgfm" else 1
    return Value(printed, unit, number=round(parse_number(printed) * factor, 1), unit="Nm")


def torque_rpm(raw: str) -> Value:
    _, _, printed = _torque_parts(raw)
    first, last = (parse_number(part.strip()) for part in printed.split("-"))
    return Value(printed, "rpm", text=f"{first:.0f}-{last:.0f}", unit="rpm")


def transmission(raw: str) -> Value:
    """Keep the maker's own designation; only the gear count is made explicit."""
    if m := re.fullmatch(r"DSG \((\d)\)", raw):
        return Value(raw, text=f"DSG, {m[1]}-speed")
    if m := re.fullmatch(r"Tiptronic de (\d) velocidades", raw):
        return Value(raw, text=f"Tiptronic, {m[1]}-speed")
    raise ValueError(f"unrecognised transmission: {raw!r}")


def all_wheel_drive(raw: str) -> Value:
    # '-' rules out 4MOTION. It does not say which axle is driven.
    return Value(raw, text={"x": "all-wheel drive (4MOTION)", "-": "4MOTION not available"}[raw])


def availability(raw: str) -> Value:
    return Value(raw, text={"x": "yes", "-": "no", "o": "optional"}[raw])
