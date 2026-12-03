import logging
import sys
import types
from pathlib import Path

# Resolve absolute `backend.app.*` imports when running locally or on Vercel serverless (/var/task).
# Vercel mounts `backend/` directly as `/var/task` (without a parent `backend/` package directory or
# editable install), so this lightweight shim preserves `backend.app.*` imports across local, pytest,
# Docker, and Vercel deployments without restructuring the deployment root.
_backend_root = Path(__file__).resolve().parent.parent
if str(_backend_root.parent) not in sys.path:
    sys.path.insert(0, str(_backend_root.parent))
if str(_backend_root) not in sys.path:
    sys.path.insert(0, str(_backend_root))

if "backend" not in sys.modules:
    _backend_pkg = types.ModuleType("backend")
    _backend_pkg.__path__ = [str(_backend_root)]
    sys.modules["backend"] = _backend_pkg

from fastapi import FastAPI, Request, status
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from fastapi.exceptions import RequestValidationError
from contextlib import asynccontextmanager
from starlette.exceptions import HTTPException as StarletteHTTPException
from backend.app.core.config import settings
from backend.app.core.logging import setup_logging, sanitize_url
from backend.app.middleware.logging_middleware import LoggingMiddleware
from backend.app.api.v1.router import api_router
from backend.app.models.base import Base
import backend.app.models  # Ensure all model tables registered
from backend.app.db.session import engine
from backend.app.services.event_stream import stream_broker
from backend.app.services.queue import event_queue

# Initialize structured logging configuration
setup_logging()
logger = logging.getLogger("app.main")

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Only auto-create tables in local development; production/staging use Alembic migrations.
    env = (settings.APP_ENV or "development").lower()
    is_local_dev = env in ("development", "dev", "local") and not settings.TESTING
    if is_local_dev:
        try:
            async with engine.begin() as conn:
                await conn.run_sync(Base.metadata.create_all)
            logger.info("Development database schema initialized for %s", sanitize_url(settings.DATABASE_URL))
        except Exception as e:
            logger.warning("Could not auto-create development tables: %s", e)
    elif env not in ("test", "testing") and not settings.TESTING:
        logger.info(
            "Database schema managed via Alembic migrations for %s (APP_ENV=%s).",
            sanitize_url(settings.DATABASE_URL),
            settings.APP_ENV,
        )

    # Start Redis Pub/Sub subscriber bridge so worker broadcasts reach API WS/SSE clients
    should_run_pubsub = bool(not settings.VERCEL and env not in ("test", "testing") and not settings.TESTING)
    if should_run_pubsub:
        await stream_broker.start_pubsub(subscribe=True)

    # Start embedded background worker only when explicitly enabled (never in serverless Vercel)
    should_run_embedded_worker = bool(settings.RUN_EMBEDDED_WORKER and not settings.VERCEL)
    if should_run_embedded_worker:
        await event_queue.start_worker()
    yield
    # Graceful shutdown of embedded queue worker and Pub/Sub bridge
    if should_run_embedded_worker:
        await event_queue.stop_worker()
    if should_run_pubsub:
        await stream_broker.stop_pubsub()

# Instantiate FastAPI application
app = FastAPI(
    title=settings.APP_NAME,
    description="Production-ready async FastAPI backend for Darkrai - Event-Driven GitHub Automation Platform.",
    version="1.0.0",
    debug=settings.DEBUG,
    lifespan=lifespan,
)

# Apply CORS (Cross-Origin Resource Sharing) middleware
# Configured via BACKEND_CORS_ORIGINS from env/config settings
if settings.BACKEND_CORS_ORIGINS:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[str(origin) for origin in settings.BACKEND_CORS_ORIGINS],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

# Attach request-response performance and trace logging middleware
app.add_middleware(LoggingMiddleware)

# Include v1 routes under '/api/v1' path prefix
app.include_router(api_router, prefix="/api/v1")

@app.get("/")
@app.head("/")
async def root() -> JSONResponse:
    """Root endpoint welcoming requests and confirming service availability."""
    return JSONResponse(
        status_code=status.HTTP_200_OK,
        content={
            "status": "online",
            "app": settings.APP_NAME,
            "docs_url": "/docs",
            "health_check": "/api/v1/health"
        }
    )

@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    """Interceptors custom exception responses for HTTP exceptions."""
    logger.warning("HTTP error occurred: %s %s - Status %s: %s", 
                   request.method, request.url.path, exc.status_code, exc.detail)
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detail},
    )

@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError) -> JSONResponse:
    """Interceptors validation error responses and structures parameter errors."""
    safe_errors = jsonable_encoder(exc.errors(), custom_encoder={Exception: str})
    logger.warning("Request validation failed: %s %s - Errors: %s", 
                   request.method, request.url.path, safe_errors)
    return JSONResponse(
        status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
        content={
            "detail": "Validation error",
            "errors": safe_errors
        },
    )

@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception) -> JSONResponse:
    """Fallback catch-all handler for unhandled runtime exceptions."""
    logger.error("Unhandled runtime exception: %s %s - Error: %s", 
                 request.method, request.url.path, str(exc), exc_info=True)
    return JSONResponse(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        content={"detail": "Internal server error occurred."},
    )
