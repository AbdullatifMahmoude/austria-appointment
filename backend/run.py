import sys
import asyncio
import os
from pathlib import Path

# Docker builds install browsers in /ms-playwright. FastAPI Cloud's Python
# runtime does not use the Dockerfile, so fall back to writable /tmp there.
default_browser_path = "/ms-playwright" if Path("/ms-playwright").exists() else "/tmp/ms-playwright"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", default_browser_path)

# CRITICAL: Set ProactorEventLoop policy BEFORE importing uvicorn.
# This is required on Windows for Playwright to create subprocesses.
# Uvicorn's --reload flag will override this, so reload=False is required.
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import uvicorn

if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8000))
    uvicorn.run("app.main:app", host="0.0.0.0", port=port, reload=False)
