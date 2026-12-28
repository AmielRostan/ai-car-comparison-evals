"""Proposals that tie one column of a sheet to one model year.

Most sheets do not print their model year. A proposal says which year is likely, what supports it
and what is still open. It is written by the research and decides nothing: only a person can
approve it, see app/repositories/mappings.py.
"""

import re
from datetime import date
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, model_validator

from app.config import REPO_ROOT
from app.research.documents import DOCUMENTS, ResearchDocument
from app.research.manifest import Strict, Text, Url

PROPOSALS_PATH = REPO_ROOT / "data" / "research" / "mapping_proposals.json"


def states_year(quote: str, year: int) -> bool:
    return re.search(rf"(?<!\d){year}(?!\d)", quote) is not None


class MappingEvidence(Strict):
    # supports: states this model year for this car. contradicts: states another one.
    # context: helps the reviewer, but states no model year.
    stance: Literal["supports", "contradicts", "context"]
    url: Url
    title: Text
    publisher: Text
    market: Literal["AR"]
    published: date | None  # when the page came out, which is never a model year
    access: Literal["read", "refused"]  # refused: the site turns automated visits away
    quote: Text | None = None  # exact words that state a year
    note: Text | None = None

    @model_validator(mode="after")
    def check_quote(self) -> Self:
        if self.stance == "context":
            if self.quote:
                raise ValueError(f"{self.url}: context states no model year, so it has no quote")
        elif self.access != "read" or not self.quote:
            raise ValueError(f"{self.url}: only a quote from a page that was read can count")
        return self


class MappingProposal(Strict):
    id: Text
    source_id: Text  # entry in the manifest
    trim: Text  # one column of the sheet
    model_year: int
    confidence: Literal["low", "medium", "high"]
    rationale: Text
    uncertainties: tuple[Text, ...] = Field(min_length=1)
    evidence: tuple[MappingEvidence, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def check_evidence(self) -> Self:
        for item in self.evidence:
            if item.quote and states_year(item.quote, self.model_year) != (
                item.stance == "supports"
            ):
                raise ValueError(f"{self.id}: the quote of {item.url} does not fit its stance")
        if self.needs_evidence and self.confidence != "low":
            raise ValueError(f"{self.id}: without a stated year the confidence is low")
        return self

    @property
    def needs_evidence(self) -> bool:
        """Nothing that was read states the year. A date of publication does not count."""
        return not any(item.stance == "supports" for item in self.evidence)


class MappingProposals(Strict):
    version: Literal[1]
    researched_on: date
    proposals: tuple[MappingProposal, ...]


def load_proposals(
    path: Path = PROPOSALS_PATH, documents: tuple[ResearchDocument, ...] = DOCUMENTS
) -> tuple[MappingProposal, ...]:
    proposals = MappingProposals.model_validate_json(path.read_text(encoding="utf-8")).proposals
    known = {document.source_id: document for document in documents}
    for proposal in proposals:
        document = known.get(proposal.source_id)
        if document is None or proposal.trim not in document.trims:
            raise ValueError(f"{proposal.id}: no such sheet or column")
        if document.year_printed:
            raise ValueError(f"{proposal.id}: the sheet prints its model year")
    if len({p.id for p in proposals}) != len(proposals):
        raise ValueError("a mapping id appears twice")
    if len({(p.source_id, p.trim, p.model_year) for p in proposals}) != len(proposals):
        raise ValueError("a mapping appears twice")
    return proposals
