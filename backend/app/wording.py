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
    # From the research sheets.
    ("engine_name", "1.5L GTDI"): "1.5L GTDI",
    ("engine_name", "1.5L TURBO DOHC i-VTEC"): "1.5L TURBO DOHC i-VTEC",
    ("engine_name", "2.0L GTDi Ecoboost"): "2.0L GTDi Ecoboost",
    ("fuel_type", "diesel"): "diésel",
    ("transmission", "manual"): "manual",
    ("transmission", "automatic"): "automática",
    ("transmission", "automatic, 6-speed"): "automática de 6 velocidades",
    ("transmission", "automatic, CVT"): "automática CVT",
    ("transmission", "automatic, CVT with 7 steps"): "automática CVT de 7 velocidades",
    ("transmission", "automatic, CVT with 8 steps"): "automática CVT de 8 velocidades",
    ("drivetrain", "front-wheel drive"): "tracción delantera",
    ("drivetrain", "all-wheel drive"): "tracción integral",
    ("drivetrain", "all-wheel drive, on demand"): "tracción integral a demanda",
}
# Conditions printed by a source next to a value: stored code -> wording shown with the value.
MEASUREMENT_CONDITIONS = {
    "without_mirrors": "sin espejos",
    "without_roof_rack": "sin portaequipajes de techo",
    "without_roof_bars": "sin barras de techo",
    "third_row_folded": "con la tercera fila de asientos rebatida",
    "seats_up": "sin rebatir los asientos",
    "to_load_cover": "medida hasta la cortina del baúl",
}
# How the importer marks a claim whose source gives a value without naming the trim.
NO_TRIM_NOTE = "names no trim"


def strip_invisible(text: str) -> str:
    """Remove zero-width and direction marks, and turn control characters into spaces."""
    kept = (" " if unicodedata.category(c) == "Cc" else c for c in text)
    return "".join(c for c in kept if unicodedata.category(c) != "Cf")
