import asyncio
from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from app.core.config import settings
from typing import Dict, Optional


class BrowserManager:
    """
    Manages a single global Chromium instance and provides isolated
    browser contexts for each reservation.
    """

    def __init__(self):
        self.playwright = None
        self.browser: Optional[Browser] = None
        self.contexts: Dict[int, BrowserContext] = {}
        self.pages: Dict[int, Page] = {}
        self._lock = asyncio.Lock()

    async def start(self):
        """Initialize the global browser instance."""
        async with self._lock:
            if not self.playwright:
                self.playwright = await async_playwright().start()
            if not self.browser:
                # Launch Chromium once
                self.browser = await self.playwright.chromium.launch(
                    headless=settings.HEADLESS,
                    args=[
                        "--no-sandbox",
                        "--disable-dev-shm-usage",
                        "--disable-gpu",
                        "--disable-features=IsolateOrigins,site-per-process",
                    ]
                )
                print("Global browser instance started")

    async def get_context(self, reservation_id: int) -> BrowserContext:
        """Returns or creates a specific context for a reservation."""
        async with self._lock:
            if not self.browser or not self.browser.is_connected():
                await self.start()

            if reservation_id in self.contexts:
                context = self.contexts[reservation_id]
                try:
                    # Check if context is alive
                    _ = context.pages
                    return context
                except Exception:
                    await self.close_reservation_context(reservation_id)

            print(f"[{reservation_id}] Creating new browser context")
            context = await self.browser.new_context(
                user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                viewport={'width': 1280, 'height': 800}
            )
            await context.route("**/*", self._handle_route)
            
            # Warm up the context session
            try:
                print(f"[{reservation_id}] Warming up session...")
                await context.request.get(settings.BASE_URL.split('?')[0] + "?Office=Kairo", timeout=10000)
            except Exception as e:
                print(f"[{reservation_id}] Warm-up failed: {e}")

            self.contexts[reservation_id] = context
            return context

    async def get_page(self, reservation_id: int) -> Page:
        """Returns or creates a specific page for a reservation."""
        context = await self.get_context(reservation_id)
        
        async with self._lock:
            page = self.pages.get(reservation_id)
            if page and not page.is_closed():
                return page
                
            print(f"[{reservation_id}] Creating new page")
            page = await context.new_page()
            self.pages[reservation_id] = page
            return page

    async def get_context_and_page(self, reservation_id: int):
        """Legacy helper for backward compatibility."""
        context = await self.get_context(reservation_id)
        page = await self.get_page(reservation_id)
        return context, page

    async def _handle_route(self, route):
        """Intercepts and blocks heavy resources (images, fonts, media), except captchas."""
        resource_type = route.request.resource_type
        url = route.request.url.lower()

        # Always ALLOW Captcha images ( embassy uses botdetect/get=image )
        if any(x in url for x in ["captchaimage", "botdetect", "get=image"]):
            await route.continue_()
            return

        # Block images, fonts, and media
        if resource_type in ["image", "font", "media"]:
            await route.abort()
        # Also block analytics/trackers if any (optional but good for speed)
        elif any(domain in url for domain in ["google-analytics", "doubleclick", "facebook"]):
            await route.abort()
        else:
            await route.continue_()

    async def close_reservation_context(self, reservation_id: int):
        """Close context and page for a specific reservation."""
        async with self._lock:
            page = self.pages.get(reservation_id)
            if page:
                try:
                    await page.close()
                except: pass
                del self.pages[reservation_id]

            context = self.contexts.get(reservation_id)
            if context:
                try:
                    await context.close()
                except: pass
                del self.contexts[reservation_id]

    async def stop(self):
        """Shutdown everything."""
        async with self._lock:
            for rid in list(self.pages.keys()):
                await self.close_reservation_context(rid)
            
            if self.browser:
                await self.browser.close()
                self.browser = None
            if self.playwright:
                await self.playwright.stop()
                self.playwright = None
            print("Global browser instance stopped")


# Global instance
browser_manager = BrowserManager()
