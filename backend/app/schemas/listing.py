from typing import Literal

from pydantic import BaseModel, Field

Currency = Literal["USD", "ARS"]
# Against the budget of the question. listed: it gave none. other_currency: it cannot be compared.
Fit = Literal["listed", "within", "above", "other_currency"]


class Listing(BaseModel):
    """One advert as it was read on one day. Every field is what the seller says."""

    id: int
    model_slug: str
    make: str
    model: str
    body: Literal["suv", "sedan"] = Field(description="Set by this project, not by the advert.")
    title: str | None
    year: int | None
    trim: str | None = Field(description="As advertised. Nobody confirmed the exact variant.")
    price: int
    currency: Currency
    mileage_km: int | None
    location: str | None
    site: str
    url: str | None
    observed_at: str
    days_since_observed: int
    confidence: Literal["low", "medium", "high"] | None
    reviewed: bool
    warnings: list[str]
    duplicate_of: int | None = None


class FoundListing(Listing):
    fit: Fit
    price_usd: int | None = Field(
        default=None, description="Only with an exchange rate that the user gave."
    )


class ListingResults(BaseModel):
    items: list[FoundListing]
    exchange_rate: float | None = Field(description="ARS for one USD, as the user gave it.")


class ListingOverview(BaseModel):
    listings: list[Listing]
    notice: str
