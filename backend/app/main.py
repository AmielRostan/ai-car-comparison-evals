from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI

from app.api import (
    candidates,
    chat,
    diagnostics,
    feedback,
    health,
    listings,
    mappings,
    review,
    safeguards,
)
from app.chat.ollama import LanguageModel, OllamaClient
from app.config import get_db_path, get_ollama_settings, get_traces_path
from app.db.database import init_db
from app.observability.store import TraceStore


def create_app(db_path: Path | None = None, llm: LanguageModel | None = None) -> FastAPI:
    resolved_path = db_path or get_db_path()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        init_db(resolved_path)
        yield

    app = FastAPI(title="AI Car Comparison & Evals", version="0.1.0", lifespan=lifespan)
    app.state.db_path = resolved_path
    app.state.traces = TraceStore(get_traces_path(resolved_path))
    app.state.mappings = None  # None: the project's own files. Tests put theirs here.
    app.state.llm = llm or OllamaClient(get_ollama_settings())
    safeguards.install(app)
    app.include_router(health.router)
    app.include_router(candidates.router, prefix="/api/v1")
    app.include_router(listings.router, prefix="/api/v1")
    app.include_router(review.router, prefix="/api/v1")
    app.include_router(mappings.router, prefix="/api/v1")
    app.include_router(chat.router, prefix="/api/v1")
    app.include_router(feedback.router, prefix="/api/v1")
    app.include_router(diagnostics.router, prefix="/api/v1")
    return app


app = create_app()
