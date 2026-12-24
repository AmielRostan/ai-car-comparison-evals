from typing import Literal

from pydantic import BaseModel, Field


class VehicleCandidate(BaseModel):
    id: int
    slug: str
    make: str
    name: str
    candidate_year_from: int
    candidate_year_to: int | None = Field(description="Null means open-ended (for example, 2017+).")
    review_status: Literal["unreviewed", "verified", "rejected"]
