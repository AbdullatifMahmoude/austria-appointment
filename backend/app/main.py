import sys
import asyncio
import os
import subprocess
from pathlib import Path

# Docker builds install browsers in /ms-playwright. FastAPI Cloud's Python
# runtime does not use the Dockerfile, so fall back to writable /tmp there.
default_browser_path = "/ms-playwright" if Path("/ms-playwright").exists() else "/tmp/ms-playwright"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", default_browser_path)

# The standard ProactorEventLoop is required for Playwright on Windows
# to handle subprocesses. We must set it before any other imports.
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager

from app.database import engine, Base, SessionLocal
from app.api import persons, monitors, reservations, websocket as ws_module
from app.bot.monitor import monitor_service
from app.core.config import settings
from app import crud

# Determine frontend directory
BASE_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

def _ensure_playwright_browsers():
    """Ensure Chromium exists for the active runtime.

    FastAPI Cloud may run the Python app directly instead of building the
    Dockerfile, so the browser has to be installed into writable /tmp on cold
    start. This runs once during app startup, not inside every browser launch.
    """
    if settings.BROWSER_WS_ENDPOINT:
        print("Remote browser endpoint configured; skipping local Chromium install.")
        return

    browser_path = os.environ.get("PLAYWRIGHT_BROWSERS_PATH", "")
    print(f"Ensuring Playwright Chromium browser is installed at {browser_path}...")
    result = subprocess.run(
        [sys.executable, "-m", "playwright", "install", "--with-deps", "chromium"],
        capture_output=True,
        text=True,
        timeout=300,
        env=os.environ.copy(),
    )
    if result.returncode != 0:
        raise RuntimeError(
            "Playwright Chromium install failed.\n"
            "FastAPI Cloud must allow installing Linux system dependencies for Chromium "
            "(for example libglib-2.0.so.0), or the app must run from the Dockerfile.\n"
            f"STDOUT:\n{result.stdout}\n"
            f"STDERR:\n{result.stderr}"
        )
    print("Playwright Chromium browser ready.")

@asynccontextmanager
async def lifespan(app: FastAPI):
    loop = asyncio.get_running_loop()

    # Verify event loop type on startup (Playwright requirement on Windows)
    if sys.platform == 'win32':
        loop_name = type(loop).__name__
        if 'Proactor' not in loop_name:
            raise RuntimeError(
                f"\n\nFATAL ERROR: Event loop is {loop_name}.\n"
                "Playwright REQUIRES 'ProactorEventLoop' on Windows.\n"
                "Please run the app using 'python run.py' instead of the uvicorn CLI.\n"
            )

    await loop.run_in_executor(None, _ensure_playwright_browsers)

    # Create tables (run in thread to avoid blocking event loop)
    try:
        await loop.run_in_executor(None, lambda: Base.metadata.create_all(bind=engine))
        print("Database tables verified/created")
        # Seed reservations from config immediately so they're available before any requests
        db = SessionLocal()
        try:
            crud.seed_reservations(db, settings.AVAILABLE_CALENDARS)
            print(f"Seeded {len(settings.AVAILABLE_CALENDARS)} calendars into DB")
        finally:
            db.close()
    except Exception as e:
        print(f"Database initialization error: {e}")
        # Note: In production, you might want to exit here if DB is critical
        # but for now we'll allow startup to continue so we can see logs/errors.

    # Start monitors in the background so we don't block app startup
    # (Important for server health checks)
    asyncio.create_task(monitor_service.start())
    yield
    # Shutdown
    await monitor_service.stop()


app = FastAPI(
    title="Austria Appointment Bot",
    description="Automated appointment booking system for Austrian Embassy",
    version="2.0.0",
    lifespan=lifespan
)

# CORS
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],  # Configure properly for production
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Include routers
app.include_router(reservations.router)
app.include_router(persons.router)
app.include_router(monitors.router)


@app.websocket("/ws")
async def websocket_endpoint(websocket: WebSocket):
    await ws_module.websocket_endpoint(websocket)


@app.get("/calendars")
def get_calendars():
    return settings.AVAILABLE_CALENDARS


# Serve frontend index.html at root
@app.get("/")
async def serve_frontend():
    index_path = FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(index_path)
    return {"message": "Frontend index.html not found", "path": str(index_path)}


# Mount static files for css/js/etc.
if FRONTEND_DIR.exists():
    app.mount("/", StaticFiles(directory=str(FRONTEND_DIR)), name="frontend")
