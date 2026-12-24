import sqlite3

from app.schemas.vehicle import VehicleCandidate


def list_vehicle_candidates(connection: sqlite3.Connection) -> list[VehicleCandidate]:
    rows = connection.execute(
        """
        SELECT id, slug, make, name, candidate_year_from, candidate_year_to, review_status
        FROM vehicle_model
        ORDER BY id
        """
    )
    return [VehicleCandidate(**dict(row)) for row in rows]
