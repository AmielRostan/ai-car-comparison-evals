import hashlib

from pathlib import Path

from fastapi import APIRouter, HTTPException, Response, status

from app.api.dependencies import CurrentReviewer, DbConnection
from app.config import SPECS_DIR
from app.repositories.review import (
    DecisionRefused,
    SpecificationNotFound,
    decide,
    load_review_queue,
    verify_batch,
)
from app.schemas.review import (
    BatchRequest,
    BatchResult,
    DecisionRequest,
    ReviewerIdentity,
    ReviewQueue,
)

router = APIRouter(tags=["evidence review"])


@router.get("/specifications")
def get_specifications(connection: DbConnection) -> ReviewQueue:
    """Extracted claims, and separately the fields their sources do not give."""
    return load_review_queue(connection)


@router.get("/reviewer")
def get_current_reviewer(reviewer: CurrentReviewer) -> ReviewerIdentity:
    return ReviewerIdentity(name=reviewer.name)


@router.post("/specifications/{specification_id}/decisions", status_code=204)
def post_decision(
    specification_id: int,
    request: DecisionRequest,
    connection: DbConnection,
    reviewer: CurrentReviewer,
) -> None:
    """Record one decision. The reviewer comes from the token, never from the body."""
    try:
        decide(connection, specification_id, request, reviewer)
    except SpecificationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such specification.") from None
    except DecisionRefused as refusal:
        raise HTTPException(status.HTTP_409_CONFLICT, str(refusal)) from None


@router.post("/review-batches")
def post_batch(
    request: BatchRequest, connection: DbConnection, reviewer: CurrentReviewer
) -> BatchResult:
    """Verify the listed claims of one variant, all or none. Repeating a batch changes nothing."""
    try:
        return verify_batch(connection, request, reviewer)
    except SpecificationNotFound:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No such specification.") from None
    except DecisionRefused as refusal:
        raise HTTPException(status.HTTP_409_CONFLICT, str(refusal)) from None


def pdf_response(folder: Path, file_name: str | None, sha256: str | None) -> Response:
    """A local PDF, but only if it is still the exact file its hash describes."""
    path = folder / file_name if file_name else None
    if path is None or not path.is_file():
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No local file for this source.")
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != sha256:
        raise HTTPException(status.HTTP_409_CONFLICT, "The local file is not the imported one.")
    return Response(content, media_type="application/pdf")


@router.get("/sources/{source_id}/file")
def get_source_file(source_id: int, connection: DbConnection) -> Response:
    """The local PDF, but only if it is still the exact file that was imported."""
    source = connection.execute(
        "SELECT file_name, content_sha256 FROM evidence_source WHERE id = ?", (source_id,)
    ).fetchone()
    if source is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No local file for this source.")
    return pdf_response(SPECS_DIR, source["file_name"], source["content_sha256"])
