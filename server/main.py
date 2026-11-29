# ============================================================================
# VoiceLink — Inference Server Entry Point
# ============================================================================
#
# WHAT THIS FILE DOES:
# 1. Creates the FastAPI application
# 2. Loads the TTS model on startup (in a lifespan context manager)
# 3. Mounts the API routers (/v1/tts, /v1/voices, /v1/health)
# 4. Runs with Uvicorn when executed directly
#
# HOW TO RUN:
#   From the VoiceLink project root:
#     python -m server.main
#
#   Or with uvicorn directly (supports hot-reload for development):
#     uvicorn server.main:app --host 127.0.0.1 --port 7860 --reload
#
# LIFESPAN:
# FastAPI's lifespan context manager handles startup and shutdown.
# This is where we load the model (startup) and unload it (shutdown).
# The model stays in memory for the entire lifetime of the server.
# ============================================================================

import os

# Must come before numpy is imported. OpenBLAS reserves buffers for every CPU
# thread when numpy loads (+495 MB committed on a 16-thread PC, +13 MB with 1).
# We use numpy only for light array work; torch has its own thread pool.
os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")

import asyncio
import socket
import sys
import time
import logging
import warnings
from contextlib import asynccontextmanager

# Suppress noisy third-party warnings before any imports trigger them
# 1) sox package uses Python logging to warn about missing SoX binary
logging.getLogger("sox").setLevel(logging.CRITICAL)
# 2) sox __init__ runs `os.popen('sox -h')` which writes to stderr via shell;
#    force-import sox early with stderr suppressed so later faster-qwen3-tts gets cached module
_real_stderr_fd = os.dup(2)
_devnull_fd = os.open(os.devnull, os.O_WRONLY)
os.dup2(_devnull_fd, 2)
try:
    import sox  # noqa: F401 — cached for faster-qwen3-tts later
except Exception:
    pass
os.dup2(_real_stderr_fd, 2)
os.close(_real_stderr_fd)
os.close(_devnull_fd)
# 3) flash-attn / transformers advisory warnings
os.environ["TRANSFORMERS_NO_ADVISORY_WARNINGS"] = "1"
warnings.filterwarnings("ignore", message=".*flash.attn.*")
warnings.filterwarnings("ignore", message=".*Torch was not compiled with flash attention.*")

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from loguru import logger

from server.config import settings


def claim_port() -> "socket.socket":
    """
    Bind the server port before the slow model load, or exit.

    uvicorn only binds after startup finishes, so while the model loads (~30 s)
    nothing is listening yet and a second copy would also start, loading a
    second model onto the GPU. A bound socket makes later copies fail at once
    (no SO_REUSEADDR: on Windows that would let them share the port).
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.bind((settings.server.host, settings.server.port))
    except OSError:
        print(
            f"VoiceLink server already running on {settings.server.host}:{settings.server.port}; exiting.",
            file=sys.stderr,
            flush=True,
        )
        sys.exit(1)
    return sock


# Only when run as the server (not when imported, e.g. by tests or uvicorn --reload)
_port_sock = claim_port() if __name__ == "__main__" else None

from server.models import load_model
from server.models.base import Qwen3Error
from server.routers.tts import router as tts_router, set_model, set_start_time
from server.routers.qwen3 import router as qwen3_router, purge_unsaved_voices


def setup_logging():
    """
    Configure loguru for nice colored output.

    Loguru replaces Python's built-in logging with:
    - Colored output by default
    - Easy file rotation
    - Better exception formatting
    - No boilerplate (just `from loguru import logger; logger.info("hi")`)
    """
    # Remove default handler, add our own
    logger.remove()
    logger.add(
        sys.stderr,
        level=settings.server.log_level,
        format=(
            "<green>{time:HH:mm:ss}</green> | "
            "<level>{level: <8}</level> | "
            "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> | "
            "<level>{message}</level>"
        ),
        colorize="NO_COLOR" not in os.environ,  # the app sets NO_COLOR so server.log is plain text
    )


@asynccontextmanager
async def lifespan(app: FastAPI):
    """
    Manages server startup and shutdown.

    Startup:  Load the TTS model into memory (GPU/CPU).
    Shutdown: Unload the model, free memory.

    This runs BEFORE any requests are accepted (startup)
    and AFTER all requests are done (shutdown).
    """
    # --- STARTUP ---
    setup_logging()
    set_start_time(time.time())

    logger.info("=" * 60)
    logger.info("  VoiceLink Inference Server starting...")
    logger.info("=" * 60)
    logger.info(f"Host:  {settings.server.host}")
    logger.info(f"Port:  {settings.server.port}")
    logger.info(f"Model: {settings.model.default_model}")
    if settings.model.qwen3_enabled:
        logger.info(f"Qwen3: enabled (tier={settings.model.qwen3_tier}, lazy-loaded)")
    else:
        logger.info("Qwen3: disabled")

    purge_unsaved_voices()

    # Load the TTS model
    t0 = time.perf_counter()
    model = None
    try:
        model = load_model(
            settings.model.default_model,
            lang_code=settings.model.kokoro_lang_code,
            device=settings.model.device,
        )
        set_model(model)
        elapsed = time.perf_counter() - t0
        logger.info(f"Model loaded in {elapsed:.1f}s")

        # The first synthesis pays GPU/kernel warm-up (~4 s). Do it now, before
        # the server accepts requests, so no user request waits for it.
        t0 = time.perf_counter()
        try:
            await asyncio.to_thread(
                lambda: list(model.synthesize("Warming up the voice engine.", voice=settings.model.kokoro_default_voice))
            )
            logger.info(f"Warm-up synthesis took {time.perf_counter() - t0:.1f}s")
        except Exception as e:
            logger.warning(f"Warm-up synthesis failed (first request will be slow): {e}")
    except Exception as e:
        logger.error(f"Failed to load model: {e}")
        logger.error("Server will start but TTS will return 503 errors.")
    # The kokoro package replaces our log handler with a colored one when imported
    setup_logging()

    logger.info("")
    logger.info(f"Server ready at http://{settings.server.host}:{settings.server.port}")
    logger.info(f"API docs at   http://{settings.server.host}:{settings.server.port}/docs")
    logger.info("")

    # --- SERVE REQUESTS ---
    yield

    # --- SHUTDOWN ---
    logger.info("Server shutting down...")
    if model is not None:
        model.unload()
    logger.info("Goodbye!")


# --- Create the FastAPI app ---
app = FastAPI(
    title="VoiceLink Inference Server",
    description=(
        "Local TTS inference server that bridges neural text-to-speech models "
        "with Windows SAPI. Provides streaming PCM audio from models like Kokoro."
    ),
    version="0.1.2",
    lifespan=lifespan,
)

# Mount routers
app.include_router(tts_router)

# Qwen3 router is always mounted — the router itself handles lazy loading.
# If Qwen3 is disabled, requests will still fail gracefully because the model
# won't be installed. This avoids conditional import issues.
app.include_router(qwen3_router)


@app.exception_handler(Qwen3Error)
async def qwen3_error_handler(request: Request, exc: Qwen3Error):
    """Qwen3 problems the user can fix (engine missing, models not downloaded...) reach the app as a readable `detail`."""
    return JSONResponse(status_code=exc.status_code, content={"detail": str(exc)})


@app.post("/v1/shutdown")
async def shutdown(request: Request):
    """
    Stop the server process (used by the VoiceLink app's Stop button).

    Loopback only. The custom header can't be sent by a web page without a CORS
    preflight, which this server never allows, so a site can't stop it.
    """
    if request.client is None or request.client.host != "127.0.0.1":
        raise HTTPException(status_code=403, detail="Local requests only")
    if request.headers.get("x-voicelink") != "1":
        raise HTTPException(status_code=403, detail="Missing X-VoiceLink header")
    logger.info("Shutdown requested")
    # Exit after the response is sent. os._exit skips teardown, but the OS frees
    # the GPU memory with the process.
    asyncio.get_running_loop().call_later(0.3, os._exit, 0)
    return {"status": "shutting down"}


# --- Direct execution ---
if __name__ == "__main__":
    import uvicorn

    uvicorn.Server(
        uvicorn.Config(
            app,
            host=settings.server.host,
            port=settings.server.port,
            log_level=settings.server.log_level.lower(),
        )
    ).run(sockets=[_port_sock])  # the socket claimed at startup
