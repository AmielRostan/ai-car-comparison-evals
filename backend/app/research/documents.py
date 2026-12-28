"""Where to look in each Argentine sheet found by the research.

Kept apart from app/ingestion/documents.py: those PDFs are part of the repository and the
assistant relies on them, these are optional local copies. Row labels, column positions and
readings hold only for the pinned file.
"""

import re
from dataclasses import dataclass, field

from app.ingestion import normalize as n
from app.ingestion.documents import TableField
from app.ingestion.normalize import NUMBER, Parser, Value


@dataclass(frozen=True)
class TickedRow:
    """A row whose value is a tick drawn as a shape, so the label is all the text there is."""

    key: str
    label: str
    text: str


@dataclass(frozen=True)
class HeadingField:
    """A fact stated by the end of each column heading, such as 'MT'."""

    key: str
    options: dict[str, str]


@dataclass(frozen=True)
class Table:
    page: int
    headings: tuple[str, ...]  # one per trim, as printed
    column_edges: tuple[float, ...]
    fields: tuple[TableField, ...]
    ticked: tuple[TickedRow, ...] = ()
    from_headings: tuple[HeadingField, ...] = ()
    left: float = 0.0  # ignore text left of this, for tables printed side by side
    top: float = 0.0  # ignore text above this, where a section repeats a row label
    scale: float = 1.0  # very large pages, shrunk to the size the reader's gaps assume

    @property
    def trims(self) -> tuple[str, ...]:
        return self.headings


@dataclass(frozen=True)
class ResearchDocument:
    source_id: str  # entry in the manifest, which holds the address and dates
    file_name: str
    sha256: str
    title: str
    model_slug: str
    model_year: int
    year_note: str  # few of these sheets print their model year
    trims: tuple[str, ...]
    tables: tuple[Table, ...]
    engine_label_key: str
    notes: dict[str, str] = field(default_factory=dict)
    # Codes of MEASUREMENT_CONDITIONS, only where the row label itself prints the condition.
    conditions: dict[str, str] = field(default_factory=dict)
    document_notes: tuple[str, ...] = ()
    # Set only if the document itself prints the model year. Without it the variant is not exact,
    # and nothing goes to the main database.
    year_printed: bool = False
    unclear: dict[str, str] = field(default_factory=dict)  # fields not to import, with the reason


# --- Parsers. Each accepts one printed form and refuses anything else.


def part(pattern: str, parse: Parser) -> Parser:
    """Parse the one part of the cell that the pattern captures."""

    def read(raw: str) -> Value:
        match = re.fullmatch(pattern, raw)
        if match is None:
            raise ValueError(f"expected {pattern}")
        return parse(match[1])

    return read


def choice(options: dict[str, str]) -> Parser:
    return lambda raw: Value(raw, text=options[raw])


def yes(text: str) -> Parser:
    """The row label states the fact and the cell confirms it."""
    return choice({"Si": text})


def comma_thousands(original_unit: str, unit: str) -> Parser:
    """'3,471' where the sheet means 3471. Only for rows checked by eye."""

    def read(raw: str) -> Value:
        if not re.fullmatch(r"\d,\d{3}", raw):
            raise ValueError("expected a comma before three digits")
        return Value(raw, original_unit, number=float(raw.replace(",", "")), unit=unit)

    return read


def kgfm(raw: str) -> Value:
    if not re.fullmatch(r"\d+[.,]\d+", raw):
        raise ValueError("expected a decimal number")
    number = round(float(raw.replace(",", ".")) * n.NM_PER_KGFM, 1)
    return Value(raw, "kgfm", number=number, unit="Nm")


def rpm(raw: str) -> Value:
    speeds = [n.parse_number(speed.strip()) for speed in re.split("[-/]", raw)]
    return Value(raw, "rpm", text="-".join(f"{speed:.0f}" for speed in speeds), unit="rpm")


def count(unit: str) -> Parser:
    return lambda raw: Value(raw, number=n.parse_number(raw), unit=unit)


CV = n.quantity("CV", "CV")
NM = n.quantity("Nm", "Nm")
MM = n.quantity("mm", "mm")
CM3 = n.quantity("cm³", "cm³")
LITRES = n.quantity("l", "l")
CYLINDERS = count("cylinders")
FIRST = rf"({NUMBER}) ?/ ?{NUMBER}"  # 'without / with mirrors' and similar pairs
SECOND = rf"{NUMBER} ?/ ?({NUMBER})"
BEFORE_SLASH = rf"({NUMBER}) ?/.+"
AFTER_SLASH = rf"{NUMBER} ?/ ?\(?([^()]+)\)?"
FRONT = "front-wheel drive"
ALL = "all-wheel drive"

NO_YEAR = "The sheet prints no model year. {year} is an assumption for a person to confirm: {why}"
NO_MARKET = "The page does not name a market. Argentina follows from {why}"
MIRRORS = "The sheet gives the width with and without mirrors; this is the figure without."

ACCORD_EXL_V6 = ResearchDocument(
    source_id="accord-sheet-2016",
    file_name="research/honda_accord_exl_v6_2016-10.pdf",
    sha256="371b72f8477e1042dc2928f2a3d0e28073a119b393a638a84221d4de820e9fa7",
    title="Honda Accord EXL V6 AT - Ficha técnica",
    model_slug="honda-accord",
    model_year=2017,
    year_note=NO_YEAR.format(
        year=2017, why="the PDF dates from October 2016, when this version went on sale."
    ),
    trims=("EXL V6",),
    tables=(
        Table(
            page=1,
            headings=("EXL V6",),
            column_edges=(300.0, 595.0),
            fields=(
                TableField("horsepower", "Potencia (CV @ rpm)", part(rf"({NUMBER}) @ .+", CV)),
                TableField("torque", "Torque (Kg.m @ rpm)", part(rf"({NUMBER}) @ .+", kgfm)),
                TableField("torque_rpm", "Torque (Kg.m @ rpm)", part(rf"{NUMBER} @ (.+)", rpm)),
                TableField(
                    "engine_displacement", "Cilindrada (cc)", comma_thousands("cc", "cm³")
                ),
                TableField("engine_cylinders", "Número de cilindros", part(r"V(\d)", CYLINDERS)),
            ),
        ),
        Table(
            page=1,
            headings=("EXL V6",),
            column_edges=(300.0, 595.0),
            top=380.0,
            fields=(
                TableField(
                    "transmission",
                    "Transmisión",
                    choice(
                        {
                            "Automática 6 velocidades con control electrónico de "
                            "aceleración": "automatic, 6-speed"
                        }
                    ),
                ),
                TableField("drivetrain", "Tracción delantera", yes(FRONT)),
                TableField(
                    "wheelbase", "Distancia entre ejes (mm)", comma_thousands("mm", "mm")
                ),
                TableField("length", "Largo (mm)", MM),
                TableField("height", "Altura (mm)", MM),
                TableField("width", "Ancho (mm)", MM),
                TableField("luggage_capacity", "Capacidad de Baúl (Lts.)", LITRES),
            ),
        ),
    ),
    engine_label_key="engine_displacement",
    notes={
        "engine_displacement": "Printed '3,471'. Read as 3471 cm³, which matches the printed "
        "bore and stroke (89 x 93 mm, six cylinders).",
        "wheelbase": "Printed '2,775'. Read as 2775 mm.",
        "width": "The sheet does not say whether mirrors are included.",
    },
    document_notes=(NO_MARKET.format(why="the Argentine launch article that carried the sheet."),),
)

CRV_LX_2016 = ResearchDocument(
    source_id="crv-sheet-2016",
    file_name="research/honda_crv_lx_2016.pdf",
    sha256="171cf26a0bc47750bb5b6a4a2903c0e5558e4eac3236ffeb53b4deee1b9c89ed",
    title="Honda CR-V 2016 - Ficha técnica",
    model_slug="honda-cr-v",
    model_year=2016,
    year_note="The cover prints '2016'. Whether 2017 cars are identical is not stated.",
    trims=("LX 2WD",),
    tables=(
        Table(
            page=1,
            headings=("LX 2WD",),
            column_edges=(480.0, 595.0),
            fields=(
                TableField("engine_cylinders", "Aleación de aluminio de 4 cilindros", lambda raw: (
                    Value(raw, number=4, unit="cylinders") if raw == "Si" else n.cylinders(raw)
                )),
                TableField("engine_displacement", "Cilindrada (cm3)", CM3),
                TableField("horsepower", "Potencia (CV / rpm)", part(BEFORE_SLASH, CV)),
                TableField("torque", "Torque (kgf.m / rpm)", part(r"(\d+\.\d)/\d+", kgfm)),
                TableField("torque_rpm", "Torque (kgf.m / rpm)", part(r"\d+\.\d/(\d+)", rpm)),
                TableField(
                    "transmission",
                    "Transmisión automática CVT (Transmisión variable continua)",
                    yes("automatic, CVT"),
                ),
                TableField("drivetrain", "Sistema de tracción delantera", yes(FRONT)),
                TableField("wheelbase", "Distancia entre ejes (mm)", MM),
                TableField("length", "Largo (mm)", MM),
                TableField("height", "Altura (mm)", MM),
                TableField("width", "Ancho (mm)", MM),
                TableField("luggage_capacity", "Volumen de carga (litros)", LITRES),
            ),
        ),
    ),
    engine_label_key="engine_displacement",
    notes={
        "luggage_capacity": "1000 litres is large for this body. The sheet does not say how it "
        "was measured, so do not compare it with volumes measured to the parcel shelf.",
        "width": "The sheet does not say whether mirrors are included.",
    },
    document_notes=(
        NO_MARKET.format(why="the Argentine launch article that carried the sheet."),
        "The equipment list never mentions stability control (VSA).",
    ),
    year_printed=True,
    unclear={
        "luggage_capacity": "the sheet does not say how the 1000 litres were measured, so the "
        "figure cannot be compared with other boots"
    },
)

CRV_EXT_2018 = ResearchDocument(
    source_id="crv-sheet-2018",
    file_name="research/honda_crv_ext_2018-03.pdf",
    sha256="3fc681289bb26564d9612153212b2b717808e27b7fd4d6820a90dd0e1f59c876",
    title="Honda New CR-V EXT AWD - Ficha técnica",
    model_slug="honda-cr-v",
    model_year=2018,
    year_note=NO_YEAR.format(year=2018, why="the sheet was published at the March 2018 launch."),
    trims=("EXT AWD",),
    tables=(
        Table(
            page=1,
            headings=("EXT AWD",),
            column_edges=(470.0, 590.0),
            fields=(
                TableField("engine_cylinders", "TIPO DE MOTOR", part(
                    r"(\d) cilindros en línea", CYLINDERS
                )),
                TableField("horsepower", "POTENCIA (CV / RPM)", part(BEFORE_SLASH, CV)),
                TableField("torque", "TORQUE (KGF.M / RPM)", part(BEFORE_SLASH, kgfm)),
                TableField("torque_rpm", "TORQUE (KGF.M / RPM)", part(AFTER_SLASH, rpm)),
                TableField("length", "LARGO (MM)", MM),
                TableField("height", "ALTURA (MM)", MM),
                TableField("width", "ANCHO (MM) / INCLUYENDO ESPEJOS LATERALES (MM)", part(
                    FIRST, MM
                )),
                TableField("wheelbase", "DISTANCIA ENTRE EJES (MM)", MM),
                TableField(
                    "luggage_capacity", "CAPACIDAD DEL BAÚL HASTA LA CORTINA (LITROS)", LITRES
                ),
                TableField("seats", "CAPACIDAD DE PASAJEROS (NRO.)", count("seats")),
            ),
            ticked=(
                TickedRow(
                    "engine_name",
                    "1.5L TURBO 16 VÁLVULAS DOHC I-VTEC® CON INYECCIÓN DIRECTA",
                    "1.5L TURBO DOHC i-VTEC",
                ),
                TickedRow(
                    "transmission",
                    "CVT DE 7 VELOCIDADES CON PADDLE SHIFT EN EL VOLANTE",
                    "automatic, CVT with 7 steps",
                ),
                TickedRow(
                    "drivetrain",
                    "SISTEMA DE TRACCIÓN AL INSTANTE (REAL TIME) AWD CON SISTEMA DE CONTROL "
                    "INTELIGENTE",
                    ALL,
                ),
            ),
        ),
    ),
    engine_label_key="engine_name",
    notes={"width": MIRRORS, "luggage_capacity": "Measured to the load cover."},
    conditions={"width": "without_mirrors", "luggage_capacity": "to_load_cover"},
    document_notes=(NO_MARKET.format(why="the Argentine launch article that carried the sheet."),),
)

KUGA = ResearchDocument(
    source_id="kuga-sheet-2016",
    file_name="research/ford_kuga_2016-12.pdf",
    sha256="5ecbea65a4a4199b7ff85dcb739cfb459a749fbe3ce69fdbc1489b8a5b17c3ab",
    title="Ford Kuga - Características y especificaciones",
    model_slug="ford-kuga",
    model_year=2017,
    year_note=NO_YEAR.format(
        year=2017, why="the PDF dates from 15 December 2016, days before the launch."
    ),
    trims=("SEL", "SEL AWD", "TITANIUM"),
    tables=(
        Table(
            page=1,
            headings=("SEL", "SEL AWD", "TITANIUM"),
            column_edges=(300.25, 361.75, 423.25, 484.75),
            scale=0.5,
            fields=(
                TableField("fuel_type", "Combustible", n.fuel),
                TableField("engine_name", "Motor", n.text),
                TableField("engine_cylinders", "Cilindros", part(r"(\d) en línea", CYLINDERS)),
                TableField("horsepower", "Potencia (CV/rpm)", part(BEFORE_SLASH, CV)),
                TableField("torque", "Torque (Nm/rpm)", part(BEFORE_SLASH, NM)),
                TableField("torque_rpm", "Torque (Nm/rpm)", part(AFTER_SLASH, rpm)),
                TableField(
                    "transmission",
                    "Transmisión",
                    choice({"Automática Secuencial - 6 Velocidades": "automatic, 6-speed"}),
                ),
                TableField("drivetrain", "Tracción", lambda raw: Value(
                    raw,
                    text=FRONT
                    if raw == "Delantera"
                    else {"Tracción Integral Inteligente AWD (All Wheel Drive": ALL}[
                        raw.removesuffix(")")
                    ],
                )),
            ),
        ),
        Table(
            page=1,
            headings=("SEL", "SEL AWD", "TITANIUM"),
            column_edges=(875.0, 936.75, 998.25, 1060.0),
            left=487.0,
            scale=0.5,
            fields=(
                TableField("length", "Largo (mm)", MM),
                TableField("width", "Ancho sin / con espejos (mm)", part(FIRST, MM)),
                TableField("height", "Altura sin / con barras de techo (mm)", part(FIRST, MM)),
                TableField("wheelbase", "Distancia entre ejes (mm)", MM),
                TableField("luggage_capacity", "Capacidad del baúl (L) / con asientos rebatidos",
                           part(FIRST, LITRES)),
            ),
        ),
    ),
    engine_label_key="engine_name",
    conditions={
        "width": "without_mirrors",
        "height": "without_roof_bars",
        "luggage_capacity": "seats_up",
    },
    notes={
        "width": MIRRORS,
        "height": "Without roof bars; 1736 mm with them.",
        "luggage_capacity": "Seats up; 1653 litres with the seats folded.",
        "engine_name": "The sheet names the engine but gives no exact displacement.",
    },
    document_notes=(
        NO_MARKET.format(why="the Argentine launch article that carried the sheet."),
        "Stray 'Trend' headings are left over from another layout; no Trend version is listed.",
    ),
)

PASSAT = ResearchDocument(
    source_id="passat-sheet-2017",
    file_name="research/volkswagen_passat_2017-03.pdf",
    sha256="aeebb8cac97f1bbb51b4d7dbb262b87271b18ea0b9fdad5adf6e017a205719d4",
    title="Nuevo Passat - Ficha técnica",
    model_slug="volkswagen-passat",
    model_year=2017,
    year_note=NO_YEAR.format(year=2017, why="the PDF dates from 27 March 2017."),
    trims=("Highline",),
    tables=(
        Table(
            page=1,
            headings=("Highline",),
            column_edges=(265.0, 375.0),
            fields=(
                TableField("horsepower", "Potencia (CV)", CV),
                TableField("engine_displacement", "Cilindrada (Cm³)", CM3),
                TableField("torque", "Torque (Kgfm/rpm)", n.torque),
                TableField("torque_rpm", "Torque (Kgfm/rpm)", n.torque_rpm),
                TableField("engine_cylinders", "Cilindros", CYLINDERS),
                TableField("transmission", "Transmisión", n.transmission),
                TableField("top_speed", "Velocidad máxima (km/h)", n.quantity("km/h", "km/h")),
                TableField(
                    "acceleration_0_100", "Aceleración 0-100km/h (seg.)", n.quantity("seg.", "s")
                ),
                TableField("fuel_type", "Combustible", n.fuel),
            ),
        ),
    ),
    engine_label_key="engine_displacement",
    document_notes=(
        NO_MARKET.format(why="its Argentine publisher and its layout, shared with the Tiguan sheet."),
    ),
)

TERRITORY = ResearchDocument(
    source_id="territory-sheet-2020",
    file_name="research/ford_territory_2020-08.pdf",
    sha256="59db72bbf619caccdc159a9c3d065d04fbcf67339f763cf5d941b54c2f672816",
    title="Ficha técnica Territory",
    model_slug="ford-territory",
    model_year=2020,
    year_note=NO_YEAR.format(
        year=2020,
        why="the sheet is from the August 2020 launch. Whether it still holds for 2021 and 2022 "
        "cars is not confirmed.",
    ),
    trims=("SEL", "TITANIUM"),
    tables=(
        Table(
            page=1,
            headings=("SEL", "TITANIUM"),
            column_edges=(281.0, 327.0, 373.0),
            fields=(
                TableField("fuel_type", "Combustible", n.fuel),
                TableField("engine_name", "Motor", n.text),
                TableField("engine_cylinders", "Cilindros", CYLINDERS),
                TableField("horsepower", "Potencia (CV/rpm)", part(BEFORE_SLASH, CV)),
                TableField("torque", "Torque (Nm/rpm)", part(BEFORE_SLASH, NM)),
                TableField("torque_rpm", "Torque (Nm/rpm)", part(AFTER_SLASH, rpm)),
                TableField(
                    "transmission",
                    "Transmisión",
                    choice({"Automática CVT (8 velocidades)": "automatic, CVT with 8 steps"}),
                ),
                TableField("drivetrain", "Tracción", choice({"Delantera": FRONT})),
                TableField("seats", "Capacidad de Pasajeros", count("seats")),
            ),
        ),
        Table(
            page=1,
            headings=("SEL", "TITANIUM"),
            column_edges=(630.0, 675.5, 721.0),
            left=373.0,
            fields=(
                TableField("height", "Altura (mm)", MM),
                TableField("width", "Ancho total con espejos / sin espejos (mm)", part(SECOND, MM)),
                TableField("luggage_capacity", "Capacidad de baúl (L)", LITRES),
                TableField("wheelbase", "Distancia entre ejes (mm)", MM),
                TableField("length", "Largo (mm)", MM),
            ),
        ),
    ),
    engine_label_key="engine_name",
    notes={"width": MIRRORS},
    conditions={"width": "without_mirrors"},
    document_notes=(NO_MARKET.format(why="the Argentine launch article that carried the sheet."),),
)

CAPTIVA_TRIMS = ("LS 2.4N FWD MT", "LT 2.4N AWD MT", "LTZ 2.2D AWD AT")
CAPTIVA = ResearchDocument(
    source_id="captiva-catalogue-2018",
    file_name="research/chevrolet_captiva_my2018.pdf",
    sha256="ea7ef32d5b51f6e1c4e5bd918e2cecf837e8600ecca13052745cdd3254ab6ca9",
    title="Catálogo Captiva",
    model_slug="chevrolet-captiva",
    model_year=2018,
    year_note="Page 7 says the features apply 'a partir del Model Year 2018'. Whether 2017 cars "
    "are identical is not stated.",
    trims=CAPTIVA_TRIMS,
    tables=(
        Table(
            page=5,
            headings=CAPTIVA_TRIMS,
            column_edges=(455.5, 548.5, 642.5, 736.5),
            fields=(
                TableField(
                    "fuel_type", "Combustible", choice({"Gasolina": "petrol", "Diesel": "diesel"})
                ),
                TableField("drivetrain", "Tracción tipo", choice({
                    "Front Wheel Drive": FRONT,
                    "All Wheel Drive on Demand": "all-wheel drive, on demand",
                })),
                TableField(
                    "engine_cylinders", "Nº de cilindros/ Nº de válvulas", part(FIRST, CYLINDERS)
                ),
                TableField("engine_displacement", "Cilindrada (cm3)", CM3),
                TableField(
                    "horsepower", "Potencia máxima (cv @ rpm)", part(rf"({NUMBER}) a .+ rpm", CV)
                ),
                TableField(
                    "torque", "Torque máximo (Nm @ rpm)", part(rf"({NUMBER}) a .+ rpm", NM)
                ),
                TableField(
                    "torque_rpm", "Torque máximo (Nm @ rpm)", part(rf"{NUMBER} a (.+) rpm", rpm)
                ),
            ),
            from_headings=(
                HeadingField("transmission", {"MT": "manual", "AT": "automatic"}),
            ),
        ),
        Table(
            page=7,
            headings=CAPTIVA_TRIMS,
            column_edges=(444.0, 538.0, 632.0, 726.0),
            top=420.0,
            fields=(
                TableField("length", "Largo total (mm)", MM),
                TableField("width", "Ancho total (mm) sin / con espejos", part(FIRST, MM)),
                TableField(
                    "height", "Altura total sin / con portaequipajes (mm)", part(FIRST, MM)
                ),
                TableField("wheelbase", "Distancia entre ejes (mm)", MM),
                TableField(
                    "luggage_capacity",
                    "Capacidad del baúl con 3° fila de asientos rebatida (litros)",
                    LITRES,
                ),
            ),
        ),
        Table(
            page=6,
            headings=CAPTIVA_TRIMS,
            column_edges=(461.5, 554.5, 648.5, 742.5),
            fields=(),
            ticked=(
                TickedRow(
                    "third_row", "Tercera fila de asientos con capacidad para 7 pasajeros", "yes"
                ),
            ),
        ),
    ),
    engine_label_key="engine_displacement",
    conditions={
        "width": "without_mirrors",
        "height": "without_roof_rack",
        "luggage_capacity": "third_row_folded",
    },
    notes={
        "transmission": "Taken from the column heading. The table prints 'Manual de 6 velocidades' "
        "under LS and 'Automática secuencial 6v' under LTZ, and leaves the LT cell blank.",
        "width": MIRRORS,
        "height": "Without the roof rack; 1756 mm with it.",
        "luggage_capacity": "Third row folded; 942 litres with the second row folded too. The "
        "volume with seven seats in use is not given.",
        "seats": "The table ticks a third row 'for 7 passengers' but has no seat count of its own.",
    },
    document_notes=(
        "The last page names General Motors de Argentina S.R.L. as the issuer.",
        "Page 7 ticks stability and traction control for LT and LTZ, not for LS.",
    ),
    year_printed=True,
)

DOCUMENTS = (ACCORD_EXL_V6, CRV_LX_2016, CRV_EXT_2018, KUGA, PASSAT, TERRITORY, CAPTIVA)
