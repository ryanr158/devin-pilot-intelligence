"""FastAPI application factory.

The dashboard is served by the same process as the API: one command starts the whole
product, which is what makes the demo trivial to run.
"""

from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from devin_pilot import __version__
from devin_pilot.api.routes import router
from devin_pilot.config import Settings, get_settings
from devin_pilot.errors import DevinPilotError
from devin_pilot.logging_config import configure_logging, get_logger

logger = get_logger(__name__)

FRONTEND_DIR = Path(__file__).resolve().parents[3] / "frontend"

DESCRIPTION = """
Devin Pilot Intelligence analyzes an engineering organization's real activity -- pull
requests, issues, reviews, CI outcomes -- and recommends **where to deploy an AI software
engineer first**, with the evidence behind every recommendation.

Every score is computed from measured engineering signals. Experiment results returned by
this API come from a **simulated** executor unless a real one is configured, and are
flagged as such.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    resolved = settings or get_settings()
    configure_logging(resolved.log_level)

    app = FastAPI(
        title="Devin Pilot Intelligence",
        description=DESCRIPTION,
        version=__version__,
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(resolved.cors_allow_origins),
        allow_methods=["*"],
        allow_headers=["*"],
    )
    app.include_router(router)

    @app.exception_handler(DevinPilotError)
    async def handle_domain_error(request: Request, error: DevinPilotError) -> JSONResponse:
        """Domain errors are expected conditions, not crashes: report them as 400s."""
        logger.warning("domain error on %s: %s", request.url.path, error)
        return JSONResponse(status_code=400, content={"detail": str(error)})

    if FRONTEND_DIR.is_dir():
        app.mount(
            "/assets",
            StaticFiles(directory=FRONTEND_DIR / "assets"),
            name="assets",
        )

        @app.get("/", include_in_schema=False)
        async def index() -> FileResponse:
            return FileResponse(FRONTEND_DIR / "index.html")

    return app


app = create_app()
