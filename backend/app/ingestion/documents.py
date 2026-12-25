"""What each supported PDF looks like and which caveats apply to it.

A profile says where to look. Values are read from the PDF, except for figures
printed only inside a picture, which are listed as `ImageReading`. Profiles are
pinned to a file hash because positions and readings hold for that file only.
"""

from dataclasses import dataclass, field

from app.ingestion import normalize as n

NOT_STATED = "Not stated in this document."

# Every variant gets one record per key: a documented value or an explicit gap.
SPEC_KEYS: dict[str, str] = {
    "horsepower": "Power",
    "torque": "Torque",
    "torque_rpm": "Torque range",
    "engine_name": "Engine name",
    "engine_displacement": "Displacement",
    "engine_cylinders": "Cylinders",
    "fuel_type": "Fuel",
    "transmission": "Transmission",
    "drivetrain": "Drivetrain",
    "acceleration_0_100": "0-100 km/h",
    "top_speed": "Top speed",
    "length": "Length",
    "width": "Width",
    "height": "Height",
    "wheelbase": "Wheelbase",
    "seats": "Seats",
    "third_row": "Third row",
    "luggage_capacity": "Luggage capacity",
    "fuel_consumption_combined": "Consumption, combined",
    "fuel_consumption_urban": "Consumption, urban",
    "fuel_consumption_extra_urban": "Consumption, extra-urban",
}


@dataclass(frozen=True)
class TableField:
    key: str
    label: str  # exact row label
    parse: n.Parser


@dataclass(frozen=True)
class ImageReading:
    """A figure printed only in a picture, transcribed by reading the rendered page."""

    key: str
    label: str
    printed: str
    parse: n.Parser


@dataclass(frozen=True)
class DocumentProfile:
    file_name: str
    sha256: str
    title: str
    model_slug: str
    model_year: int
    model_year_text: str  # must occur in the visible text or, failing that, the PDF title
    table_page: int
    trims: tuple[str, ...]  # exact column headings
    column_edges: tuple[float, ...]  # x positions in points, one more than trims
    fields: tuple[TableField, ...]
    engine_label_key: str  # the field that names the engine in the variant identity
    image_page: int | None = None
    image_readings: tuple[ImageReading, ...] = ()
    # Picture figures that contradict a table field; stored as separate claims.
    conflicting_readings: tuple[ImageReading, ...] = ()
    notes: dict[str, str] = field(default_factory=dict)  # caveats by spec key
    document_notes: tuple[str, ...] = ()


TIGUAN_ALLSPACE_2018 = DocumentProfile(
    file_name="tiguan_allspace_2018.pdf",
    sha256="9c0a578318f8d5aedd1df1e2c2c8217a07f1933245cd6ff87e0817d2d9ce48f5",
    title="Ficha técnica Tiguan Allspace MY18",
    model_slug="volkswagen-tiguan-allspace",
    model_year=2018,
    model_year_text="MY18",
    table_page=1,
    trims=("Trendline", "Comfortline", "Highline"),
    column_edges=(293.0, 338.0, 383.0, 428.5),
    fields=(
        TableField("horsepower", "Potencia (CV)", n.quantity("CV", "CV")),
        TableField("engine_displacement", "Cilindrada (Cm³)", n.quantity("cm³", "cm³")),
        TableField("torque", "Torque (Kgfm/rpm)", n.torque),
        TableField("torque_rpm", "Torque (Kgfm/rpm)", n.torque_rpm),
        TableField("engine_cylinders", "Cilindros", n.cylinders),
        TableField("transmission", "Transmisión", n.transmission),
        TableField("drivetrain", "Traccion integral 4MOTION", n.all_wheel_drive),
        TableField("top_speed", "Velocidad máxima (km/h)", n.quantity("km/h", "km/h")),
        TableField("acceleration_0_100", "Aceleración 0-100km/h (seg.)", n.quantity("seg.", "s")),
        TableField("fuel_type", "Combustible", n.fuel),
        TableField("third_row", "Tercera fila de asientos", n.availability),
    ),
    engine_label_key="engine_displacement",
    notes={
        "seats": "The sheet lists a third row of seats but never a seat count, so none is recorded.",
        "drivetrain": "The sheet only says whether 4MOTION is fitted. Where it is not, the "
        "driven axle is not stated.",
        "engine_name": "The sheet gives displacement only; it never prints a name such as 'TSI'.",
    },
    document_notes=(
        "Model year 2018 comes from 'MY18' in the PDF title metadata. It is not printed on the page.",
        "The page does not name a market. Argentina was stated by the project owner.",
        "The generation is not stated.",
        "The source link is a copy on a press site (megautos.com), byte-identical to this file. "
        "No copy on Volkswagen's own site was found.",
    ),
)

TAOS_2023 = DocumentProfile(
    file_name="taos_2023.pdf",
    sha256="b5ee39e6f213034bf65a846c4d312f4963879667354b08009d37a8d405219fc2",
    title="Taos - MY23 - Equipamiento y Especificaciones Técnicas",
    model_slug="volkswagen-taos",
    model_year=2023,
    model_year_text="MY23",
    table_page=2,
    trims=("Comfortline AT", "Highline AT", "Highline Bi Tono"),
    column_edges=(239.0, 308.0, 360.7, 412.5),
    fields=(
        TableField("engine_name", "Motor", n.text),
        TableField("engine_displacement", "Cilindrada (cm³)", n.quantity("cm³", "cm³")),
        TableField("engine_cylinders", "Cilindros", n.cylinders),
        TableField("horsepower", "Potencia (CV)", n.quantity("CV", "CV")),
        TableField("torque", "Torque máximo (Nm/rpm)", n.torque),
        TableField("torque_rpm", "Torque máximo (Nm/rpm)", n.torque_rpm),
        TableField("transmission", "Caja de cambios", n.transmission),
        TableField("length", "Largo (mm)", n.quantity("mm", "mm")),
        TableField("width", "Ancho (mm)", n.quantity("mm", "mm")),
        TableField("height", "Alto (mm)", n.quantity("mm", "mm")),
        TableField("wheelbase", "Distancia entre ejes (mm)", n.quantity("mm", "mm")),
        TableField("luggage_capacity", "Compartimento de carga (l)", n.quantity("l", "l")),
    ),
    engine_label_key="engine_name",
    image_page=3,
    image_readings=(
        ImageReading("fuel_type", "Tipo de combustible", "Nafta", n.fuel),
        ImageReading(
            "fuel_consumption_combined",
            "Ciclo mixto (L/100km)",
            "7,5",
            n.quantity("L/100km", "L/100km"),
        ),
        ImageReading(
            "fuel_consumption_urban",
            "Ciclo urbano (L/100km)",
            "9,9",
            n.quantity("L/100km", "L/100km"),
        ),
        ImageReading(
            "fuel_consumption_extra_urban",
            "Ciclo extraurbano (L/100km)",
            "6",
            n.quantity("L/100km", "L/100km"),
        ),
    ),
    conflicting_readings=(
        ImageReading(
            "engine_displacement", "Cilindrada del motor", "1.395", n.quantity("cm³", "cm³")
        ),
    ),
    notes={
        "engine_displacement": "Conflict inside the PDF: the page 2 table prints 1.398 cm³, "
        "the page 3 energy label prints 1.395 cm³. Both are recorded; at most one can be verified.",
        "width": "The sheet does not say whether mirrors are included.",
        "luggage_capacity": "The sheet does not say how it was measured or with which seat position.",
    },
    document_notes=(
        "Page 2 contains superseded text layers hidden from the reader, including a "
        "'Hero' trim and a May 2021 print date. Only visible text (November 2022) is used.",
        "The page 3 energy label is a picture. It names the model 'TAOS' without a trim; its "
        "values are applied to all three trims because they share one engine and gearbox.",
        "The generation is not stated.",
    ),
)

PROFILES = (TIGUAN_ALLSPACE_2018, TAOS_2023)
