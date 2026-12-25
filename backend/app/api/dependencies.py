import sqlite3
from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.db.database import connect
from app.reviewers import Reviewer, find_reviewer

bearer = HTTPBearer(auto_error=False)


def get_connection(request: Request) -> Iterator[sqlite3.Connection]:
    connection = connect(request.app.state.db_path)
    try:
        yield connection
    finally:
        connection.close()


DbConnection = Annotated[sqlite3.Connection, Depends(get_connection)]


def get_reviewer(
    connection: DbConnection,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> Reviewer:
    reviewer = find_reviewer(connection, credentials.credentials) if credentials else None
    if reviewer is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "A valid reviewer access token is required.",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return reviewer


CurrentReviewer = Annotated[Reviewer, Depends(get_reviewer)]
