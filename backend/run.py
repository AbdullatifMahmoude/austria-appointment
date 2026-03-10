import sys
import asyncio

# CRITICAL: Set ProactorEventLoop policy BEFORE importing uvicorn.
# This is required on Windows for Playwright to create subprocesses.
# Uvicorn's --reload flag will override this, so reload=False is required.
if sys.platform == 'win32':
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

import uvicorn

if __name__ == "__main__":
    uvicorn.run("app.main:app", host="0.0.0.0", port=8000, reload=False)
