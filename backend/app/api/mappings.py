from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status

from app.api.dependencies import CurrentReviewer, DbConnection
from app.api.review import pdf_response
from app.config import get_claims_path
from app.repositories.mappings import (
    MappingFiles,
    MappingNotFound,
    MappingRefused,
    decide_mapping,
    load_overview,
    project_files,
)
from app.schemas.mapping import MappingOverview, MappingRequest, MappingResult

router = APIRouter(prefix="/mappings", tags=["source mappings"])


def get_files(request: Request) -> MappingFiles:
    return request.app.state.mappings or project_files()


def get_claims_db(request: Request) -> Path:
    return get_claims_path(request.app.state.db_path)


Files = Annotated[MappingFiles, Depends(get_files)]
ClaimsDb = Annotated[Path, Depends(get_claims_db)]


@router.get("")
def get_mappings(connection: DbConnection, files: Files, claims_db: ClaimsDb) -> MappingOverview:
    """Proposed model years for sheets that print none, and what is imported or held back."""
    return load_overview(connection, files, claims_db)


@router.post("/{mapping_id}/decisions")
def post_mapping_decision(
    mapping_id: str,
    request: MappingRequest,
    connection: DbConnection,
    reviewer: CurrentReviewer,
    files: Files,
    claims_db: ClaimsDb,
) -> MappingResult:
    """Approve, reject or reverse one mapping. Approving imports its claims as unreviewed."""
    try:
        return decide_mapping(connection, files, claims_db, mapping_id, request, reviewer)
    except MappingNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such mapping.") from None
    except MappingRefused as refusal:
        raise HTTPException(status.HTTP_409_CONFLICT, str(refusal)) from None


@router.get("/{mapping_id}/file")
def get_mapping_file(mapping_id: str, files: Files) -> Response:
    """The local copy of the sheet, which has no source record until it is imported."""
    for proposal in files.proposals:
        if proposal.id == mapping_id:
            document = files.document(proposal)
            return pdf_response(files.specs_dir, document.file_name, document.sha256)
    raise HTTPException(status.HTTP_404_NOT_FOUND, "No such mapping.")
