import asyncio
from playwright.async_api import async_playwright, Browser, BrowserContext, Page
from app.core.config import settings
from typing import Dict, Optional, List
import random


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
        self.user_agents = [
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:123.0) Gecko/20100101 Firefox/123.0",
            "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/121.0.0.0 Safari/537.36",
        ]

    async def start(self):
        """Initialize the global browser instance."""
        async with self._lock:
            await self._ensure_browser_internal()

    async def _ensure_browser_internal(self):
        """Internal method to ensure browser is running, without lock."""
        if not self.playwright:
            print("Starting Playwright...")
            self.playwright = await async_playwright().start()
        
        should_launch = False
        if not self.browser:
            should_launch = True
        else:
            try:
                # is_connected is a property, not a method!
                if self.browser:
                    if not self.browser.is_connected:
                        should_launch = True
                else:
                    should_launch = True
            except Exception as e:
                print(f"Browser dead/unresponsive ({e}). Restarting...")
                should_launch = True
        
        if should_launch:
            if self.browser:
                print("Closing stale browser instance...")
                try:
                    await asyncio.wait_for(self.browser.close(), timeout=5.0)
                except:
                    pass
                self.browser = None
            
            # NOTE: We no longer wipe self.contexts/self.pages here.
            # Stale context entries will be cleaned up individually in get_context/get_page
            # when they are next accessed. This prevents killing other reservations
            # if only one encountered a transient browser communication issue.
            
            print("Launching new Chromium instance...")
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
            await self._ensure_browser_internal()

            if reservation_id in self.contexts:
                context = self.contexts[reservation_id]
                try:
                    # Fast check if browser is still okay
                    if not self.browser.is_connected():
                         raise Exception("Browser disconnected")
                    return context
                except Exception as e:
                    print(f"[{reservation_id}] Existing context stale: {e}")
                    await self.close_reservation_context_internal(reservation_id)
                    # Force a restart on the next call or if we retry
                    await self._ensure_browser_internal()

            print(f"[{reservation_id}] Creating new browser context")
            try:
                ua = random.choice(self.user_agents)
                context = await self.browser.new_context(
                    user_agent=ua,
                    viewport={'width': 1280, 'height': 800}
                )
                await context.route("**/*", self._handle_route)
                
                # Warm up the context session (increased timeout)
                try:
                    await context.request.get(settings.BASE_URL.split('?')[0] + "?Office=Kairo", timeout=15000)
                except Exception as e:
                    print(f"[{reservation_id}] Warm-up timed out or failed: {e}")

                self.contexts[reservation_id] = context
                return context
            except Exception as e:
                # If new_context fails with a closed error, retry once after full restart
                if "closed" in str(e).lower() or "not connected" in str(e).lower():
                    print(f"[{reservation_id}] Browser dead during new_context, forcing restart...")
                    if self.browser:
                        try: await self.browser.close()
                        except: pass
                        self.browser = None
                    await self._ensure_browser_internal()
                    
                    # Retry
                    print(f"[{reservation_id}] Retrying context creation...")
                    context = await self.browser.new_context(
                        user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
                        viewport={'width': 1280, 'height': 800}
                    )
                    await context.route("**/*", self._handle_route)
                    self.contexts[reservation_id] = context
                    return context
                else:
                    raise

    async def get_page(self, reservation_id: int) -> Page:
        """Returns or creates a specific page for a reservation."""
        # Note: get_context handles its own locking
        context = await self.get_context(reservation_id)
        
        async with self._lock:
            page = self.pages.get(reservation_id)
            if page and not page.is_closed():
                try:
                    # Quick check if page is still functional
                    await page.evaluate("1")
                    return page
                except:
                    print(f"[{reservation_id}] Page stale, recreating...")
                    pass
                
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
            return

    async def close_reservation_context_internal(self, reservation_id: int):
        """Close context and page - helper without lock."""
        page = self.pages.get(reservation_id)
        if page:
            try:
                await page.close()
            except: pass
            if reservation_id in self.pages:
                del self.pages[reservation_id]

        context = self.contexts.get(reservation_id)
        if context:
            try:
                await context.close()
            except: pass
            if reservation_id in self.contexts:
                del self.contexts[reservation_id]

    async def close_reservation_context(self, reservation_id: int):
        """Close context and page for a specific reservation."""
        async with self._lock:
            await self.close_reservation_context_internal(reservation_id)

    async def stop(self):
        """Shutdown everything."""
        async with self._lock:
            for rid in list(self.pages.keys()):
                await self.close_reservation_context_internal(rid)
            
            if self.browser:
                try:
                    await self.browser.close()
                except: pass
                self.browser = None
            if self.playwright:
                try:
                    await self.playwright.stop()
                except: pass
                self.playwright = None
            print("Global browser instance stopped")


# Global instance
browser_manager = BrowserManager()
