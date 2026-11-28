"""FastAPI app (spec 6.11). Run from backend/: uvicorn app.main:app --reload"""
from __future__ import annotations

import logging
import threading
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import get_settings
from app.deps import ApiError, require_api_key
from app.routers import accounts, read

log = logging.getLogger("api")

DESCRIPTION = """NSE/BSE event engine: stories, affected stocks, event-study evidence and alerts.

Every request needs an `X-API-Key` header (one key per integrating app); watchlist and
webhook calls also take the app's `user_id`. Not investment advice."""


def _error(status: int, code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"error": {"code": code, "message": message}})


@asynccontextmanager
async def _lifespan(_app: FastAPI):  # noqa: ANN202
    """Load the embedding model in the background at start, so the first semantic search does not
    wait for a download (fresh installs fetch BAAI/bge-small-en-v1.5 once, ~130 MB)."""
    def warm() -> None:
        try:
            from pipeline.nlp.embeddings import _get_model

            _get_model()
        except Exception as exc:  # noqa: BLE001 - search falls back to keyword results
            log.warning("embedding model not available yet: %s", exc)

    def warm_alerts() -> None:
        try:     # the watchlist back-fill uses the alert engine: load it now, not on the first "Add"
            from app.services.accounts import warm_engine

            warm_engine()
        except Exception as exc:  # noqa: BLE001 - back-fill loads it on demand instead
            log.warning("alert engine not preloaded: %s", exc)

    if not get_settings().lite_mode:     # the online snapshot loads neither (see LITE_MODE in config.py)
        threading.Thread(target=warm, name="warm-embedder", daemon=True).start()
        threading.Thread(target=warm_alerts, name="warm-alert-engine", daemon=True).start()
    yield


def create_app() -> FastAPI:
    s = get_settings()
    if not logging.getLogger().handlers:      # uvicorn configures only its own loggers: show the app's too
        logging.basicConfig(level=logging.INFO, format="%(asctime)s level=%(levelname)s logger=%(name)s %(message)s")
    app = FastAPI(title="News Impact Analyzer API", version="1.0.0", description=DESCRIPTION, lifespan=_lifespan)

    @app.middleware("http")
    async def _errors_inside_cors(request: Request, call_next):  # noqa: ANN202
        """Turn unhandled errors into the JSON error shape *inside* the CORS middleware, so the
        browser sees a 500 with CORS headers (and a real message) instead of a network error."""
        try:
            return await call_next(request)
        except Exception as exc:  # noqa: BLE001
            log.exception("unhandled error: %s", exc)
            return _error(500, "internal_error", "internal server error")

    app.add_middleware(CORSMiddleware, allow_origins=[o.strip() for o in s.frontend_origin.split(",") if o.strip()],
                       allow_methods=["GET", "POST", "DELETE"], allow_headers=["X-API-Key", "Content-Type"])

    @app.exception_handler(ApiError)
    def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return _error(exc.status, exc.code, exc.message)

    @app.exception_handler(StarletteHTTPException)
    def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {404: "not_found", 405: "method_not_allowed"}.get(exc.status_code, "http_error")
        return _error(exc.status_code, code, str(exc.detail))

    @app.exception_handler(RequestValidationError)
    def _validation(_: Request, exc: RequestValidationError) -> JSONResponse:
        first = exc.errors()[0] if exc.errors() else {}
        where = ".".join(str(x) for x in first.get("loc", []))
        return _error(422, "validation_error", f"{where}: {first.get('msg', 'invalid input')}")

    @app.exception_handler(Exception)
    def _unhandled(_: Request, exc: Exception) -> JSONResponse:
        log.exception("unhandled error: %s", exc)
        return _error(500, "internal_error", "internal server error")

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict:
        """Unauthenticated liveness probe for Docker; /api/health has the details."""
        return {"status": "ok"}

    auth = [Depends(require_api_key)]
    app.include_router(read.router, prefix="/api", dependencies=auth)
    app.include_router(accounts.router, prefix="/api", dependencies=auth)
    if s.static_dir:
        _serve_dashboard(app, s.static_dir)
    return app


def _serve_dashboard(app: FastAPI, static_dir: str) -> None:
    """Single-container deployments: serve the built dashboard from the API's own origin.
    Files are served as-is; any other path returns index.html so client-side routes work."""
    from pathlib import Path

    from fastapi.responses import FileResponse

    root = Path(static_dir).resolve()
    index = root / "index.html"
    if not index.is_file():
        log.warning("STATIC_DIR %s has no index.html; dashboard not served", root)
        return

    @app.get("/{path:path}", include_in_schema=False)
    def dashboard(path: str) -> FileResponse:
        if path.startswith("api/"):
            raise StarletteHTTPException(404, "no such endpoint")
        f = (root / path).resolve()
        if path and f.is_file() and f.is_relative_to(root):
            return FileResponse(f)
        return FileResponse(index)


app = create_app()
