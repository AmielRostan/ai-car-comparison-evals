"""Candidate seed: model names and requested year ranges only.

Nothing here is a verified fact. Engines, trims, generations, specifications,
prices and reviews must arrive later with an evidence source.
"""

import sqlite3

# (slug, make, name, year from, year to); None means open-ended.
VEHICLE_CANDIDATES: tuple[tuple[str, str, str, int, int | None], ...] = (
    ("volkswagen-tiguan-allspace", "Volkswagen", "Tiguan Allspace", 2018, 2020),
    ("volkswagen-taos", "Volkswagen", "Taos", 2022, 2023),
    ("honda-accord", "Honda", "Accord", 2017, None),
    ("honda-cr-v", "Honda", "CR-V", 2016, 2018),
    ("ford-kuga", "Ford", "Kuga", 2017, 2019),
    ("volkswagen-vento-gli", "Volkswagen", "Vento GLI", 2016, 2018),
    ("toyota-rav4", "Toyota", "RAV4", 2016, 2018),
    ("volkswagen-passat", "Volkswagen", "Passat", 2017, 2018),
    ("ford-territory", "Ford", "Territory", 2021, 2022),
    ("chevrolet-captiva", "Chevrolet", "Captiva", 2017, 2017),
    ("chevrolet-tracker", "Chevrolet", "Tracker", 2023, 2023),
)


def seed_vehicle_models(connection: sqlite3.Connection) -> None:
    """Insert missing candidates without overwriting existing rows."""
    connection.executemany(
        """
        INSERT INTO vehicle_model (slug, make, name, candidate_year_from, candidate_year_to)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT (slug) DO NOTHING
        """,
        VEHICLE_CANDIDATES,
    )
