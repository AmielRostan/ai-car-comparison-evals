from fastapi import APIRouter

from app.api.dependencies import DbConnection
from app.listings.store import notice, read_listings
from app.schemas.listing import ListingOverview

router = APIRouter(tags=["observed listings"])


@router.get("/listings")
def get_listings(connection: DbConnection) -> ListingOverview:
    """Adverts seen on one day. Asking prices in their own currency, never technical evidence."""
    listings = read_listings(connection)
    reviewed = all(listing.reviewed for listing in listings)
    text = notice([x.observed_at for x in listings], reviewed) if listings else "No hay avisos."
    return ListingOverview(listings=listings, notice=text)
