import sys
import asyncio

# The standard ProactorEventLoop is required for Playwright on Windows
# to handle subprocesses. We must set it before any other imports.
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import os
from pathlib import Path
from fastapi import FastAPI, WebSocket
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from contextlib import asynccontextmanager

from app.database import engine, Base
from app.api import persons, monitors, reservations, websocket as ws_module
from app.bot.monitor import monitor_service
from app.core.config import settings

# Determine frontend directory
BASE_DIR = Path(__file__).resolve().parent.parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

# Create tables
# Tables are created in lifespan

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Verify event loop type on startup (Playwright requirement on Windows)
    if sys.platform == 'win32':
        loop = asyncio.get_running_loop()
        loop_name = type(loop).__name__
        if 'Proactor' not in loop_name:
            raise RuntimeError(
                f"\n\nFATAL ERROR: Event loop is {loop_name}.\n"
                "Playwright REQUIRES 'ProactorEventLoop' on Windows.\n"
                "Please run the app using 'python run.py' instead of the uvicorn CLI.\n"
            )

    # Create tables (run in thread to avoid blocking event loop)
    loop = asyncio.get_running_loop()
    try:
        await loop.run_in_executor(None, lambda: Base.metadata.create_all(bind=engine))
        print("Database tables verified/created")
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
