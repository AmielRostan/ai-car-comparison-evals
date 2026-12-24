from fastapi import APIRouter

from app.api.dependencies import DbConnection
from app.repositories.vehicle_models import list_vehicle_candidates
from app.schemas.vehicle import VehicleCandidate

router = APIRouter(tags=["vehicle candidates"])


@router.get("/vehicle-candidates")
def get_vehicle_candidates(connection: DbConnection) -> list[VehicleCandidate]:
    """List seeded candidates. Year ranges are search scope, not verified facts."""
    return list_vehicle_candidates(connection)
