"""The research manifest: what was found for each candidate model, and how sure we are.

The manifest is written by hand and checked here. The rules below exist so that a search
result, a down payment or a foreign document cannot pass for evidence by accident.
"""

import re
from datetime import date
from pathlib import Path
from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.config import REPO_ROOT

MANIFEST_PATH = REPO_ROOT / "data" / "research" / "expansion_manifest.json"

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1)]
Url = Annotated[str, StringConstraints(pattern=r"^https?://[^\s/]+/\S*$")]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]

# Pages that list many cars. A price read there belongs to no particular vehicle.
RESULT_PAGES = re.compile(r"//listado\.|//autos\.mercadolibre\.|/auto/usado/[^/]+(/[^/]+)?/?$|[?&]q=")
PARTIAL_PRICE = re.compile(r"\banticipo\b|\bcuotas?\b|\bentrega\b|\bfinanciad[oa]\b", re.IGNORECASE)


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Budget(Strict):
    currency: Literal["USD"]
    target: int
    minimum: int
    maximum: int


class Blocker(Strict):
    """A source we could not use, so that missing data is not read as 'does not exist'."""

    host: Text
    problem: Text
    effect: Text


class Source(Strict):
    id: Text
    kind: Literal["manufacturer_document", "press_article"]
    title: Text
    publisher: Text  # who wrote it, not who hosts the copy
    url: Url
    published: Text | None = None  # as precise as is known: 2016, 2016-12 or 2016-12-20
    published_basis: Text | None = None
    market: Literal["AR"]  # foreign documents are not usable, so they cannot be recorded
    market_basis: Text
    covers: Text  # exact trims and engines
    file_name: Text | None = None  # relative to data/raw/specifications
    sha256: Sha256 | None = None
    note: Text | None = None

    @model_validator(mode="after")
    def check_file(self) -> Self:
        if (self.file_name is None) != (self.sha256 is None):
            raise ValueError(f"{self.id}: a local file needs its SHA-256, and the reverse")
        if self.published and not self.published_basis:
            raise ValueError(f"{self.id}: say where the date comes from")
        return self


class Candidate(Strict):
    id: Text
    generation: Text
    model_years: tuple[int, ...] = Field(min_length=1)
    engine: Text
    transmission: Text
    trims: tuple[Text, ...] = Field(min_length=1)
    # documented: a manufacturer document for Argentina describes it.
    # press_only: only Argentine press does. unresolved: sources conflict or are missing.
    evidence: Literal["documented", "press_only", "unresolved"]
    source_ids: tuple[Text, ...] = ()
    recommended: bool = False
    # supported: an accessible USD advert is inside the range. above: the accessible USD
    # adverts are over it. not_determined: no accessible USD advert.
    budget: Literal["supported", "above", "not_determined"]
    reason: Text


class Listing(Strict):
    """One advert for one car, read on its own page. An asking price, never a sale price."""

    url: Url
    site: Text
    candidate_id: Text | None = None
    page_kind: Literal["individual_listing"]
    price_basis: Literal["full_asking_price"]
    market: Literal["AR"]
    advertised_title: Text
    advertised_year: int
    advertised_trim: Text | None = None
    advertised_engine: Text | None = None
    advertised_transmission: Text | None = None
    asking_price: int = Field(gt=0)
    currency: Literal["USD", "ARS"]
    odometer_km: int | None = Field(default=None, ge=0)
    location: Text | None = None
    captured_at: date
    confidence: Literal["low", "medium"]  # nobody has checked the car or the seller
    republished_from: Url | None = None
    note: Text | None = None

    @model_validator(mode="after")
    def check_page(self) -> Self:
        if RESULT_PAGES.search(self.url):
            raise ValueError(f"{self.url} is a page of results, not one advert")
        if PARTIAL_PRICE.search(self.advertised_title):
            raise ValueError(f"{self.url}: the title suggests the price is only part of the total")
        return self


class Lead(Strict):
    """Seen, but not verified. Never imported."""

    url: Url
    summary: Text
    why_unverified: Text


class Rejected(Strict):
    url: Url
    reason: Text


class ModelResearch(Strict):
    slug: Text
    name: Text
    requested_years: tuple[int, int]
    summary: Text
    candidates: tuple[Candidate, ...] = Field(min_length=1)
    listings: tuple[Listing, ...] = ()
    leads: tuple[Lead, ...] = ()
    rejected: tuple[Rejected, ...] = ()
    sources: tuple[Source, ...] = ()
    conflicts: tuple[Text, ...] = ()
    gaps: tuple[Text, ...] = Field(min_length=1)
    next_steps: tuple[Text, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_references(self) -> Self:
        kinds = {source.id: source.kind for source in self.sources}
        candidates = {candidate.id for candidate in self.candidates}
        if len(kinds) != len(self.sources) or len(candidates) != len(self.candidates):
            raise ValueError(f"{self.slug}: repeated id")
        if sum(candidate.recommended for candidate in self.candidates) != 1:
            raise ValueError(f"{self.slug}: exactly one candidate must be recommended")
        for candidate in self.candidates:
            if unknown := set(candidate.source_ids) - set(kinds):
                raise ValueError(f"{candidate.id}: unknown sources {sorted(unknown)}")
            cited = {kinds[source_id] for source_id in candidate.source_ids}
            if candidate.evidence == "documented" and "manufacturer_document" not in cited:
                raise ValueError(f"{candidate.id}: 'documented' needs a manufacturer document")
            if candidate.evidence == "press_only" and cited != {"press_article"}:
                raise ValueError(f"{candidate.id}: 'press_only' must cite press, and only press")
        first, last = self.requested_years
        for listing in self.listings:
            if listing.candidate_id not in {None, *candidates}:
                raise ValueError(f"{listing.url}: unknown candidate {listing.candidate_id!r}")
            if not first <= listing.advertised_year <= last:
                raise ValueError(f"{listing.url}: {listing.advertised_year} was not requested")
        return self


class Manifest(Strict):
    version: Literal[1]
    researched_on: date
    budget: Budget
    blockers: tuple[Blocker, ...]
    models: tuple[ModelResearch, ...]

    @model_validator(mode="after")
    def check_whole(self) -> Self:
        slugs = [model.slug for model in self.models]
        urls = [listing.url for model in self.models for listing in model.listings]
        refused = {item.url for model in self.models for item in (*model.leads, *model.rejected)}
        if len(set(slugs)) != len(slugs):
            raise ValueError("a model appears twice")
        if len(set(urls)) != len(urls):
            raise ValueError("a listing appears twice")
        if both := refused & set(urls):
            raise ValueError(f"both accepted and refused: {sorted(both)}")
        for model in self.models:
            for candidate in model.candidates:
                self._check_budget(model, candidate)
        return self

    def _check_budget(self, model: ModelResearch, candidate: Candidate) -> None:
        prices = [
            listing.asking_price
            for listing in model.listings
            if listing.candidate_id == candidate.id and listing.currency == "USD"
        ]
        inside = any(self.budget.minimum <= price <= self.budget.maximum for price in prices)
        above = bool(prices) and min(prices) > self.budget.maximum
        found = "supported" if inside else "above" if above else "not_determined"
        if candidate.budget != found:
            raise ValueError(
                f"{candidate.id}: budget is {candidate.budget!r}, its USD adverts say {found!r}"
            )


def load_manifest(path: Path = MANIFEST_PATH) -> Manifest:
    return Manifest.model_validate_json(path.read_text(encoding="utf-8"))
