from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from app.api import candidates, health
from app.config import get_db_path
from app.db.database import init_db


def create_app(db_path: Path | None = None) -> FastAPI:
    resolved_path = db_path or get_db_path()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        init_db(resolved_path)
        yield

    app = FastAPI(title="AI Car Comparison & Evals", version="0.1.0", lifespan=lifespan)
    app.state.db_path = resolved_path
    app.include_router(health.router)
    app.include_router(candidates.router, prefix="/api/v1")
    return app


app = create_app()
