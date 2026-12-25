"""Spanish wording for stored values, shared by the golden dataset checks and the assistant."""

import unicodedata

# (spec key, normalized text value) -> wording
SPANISH_WORDING = {
    ("engine_name", "250 TSI"): "250 TSI",
    ("fuel_type", "petrol"): "nafta",
    ("transmission", "DSG, 6-speed"): "DSG de 6 velocidades",
    ("transmission", "DSG, 7-speed"): "DSG de 7 velocidades",
    ("transmission", "Tiptronic, 6-speed"): "Tiptronic de 6 velocidades",
    ("drivetrain", "4MOTION not available"): "sin tracción integral 4MOTION",
    ("drivetrain", "all-wheel drive (4MOTION)"): "con tracción integral 4MOTION",
    ("third_row", "yes"): "tercera fila",
}
# How the importer marks a claim whose source gives a value without naming the trim.
NO_TRIM_NOTE = "names no trim"


def strip_invisible(text: str) -> str:
    """Remove zero-width and direction marks, and turn control characters into spaces."""
    kept = (" " if unicodedata.category(c) == "Cc" else c for c in text)
    return "".join(c for c in kept if unicodedata.category(c) != "Cf")
