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
        import time
        self.last_restart = time.time()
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
        try:
            if not self.playwright:
                print("Starting Playwright...")
                self.playwright = await async_playwright().start()
            
            import time
            current_time = time.time()
            should_launch = False
            
            if not self.browser:
                should_launch = True
            elif current_time - self.last_restart > 43200: # 12 hours
                print("Periodic browser recycle triggered (12h limit).")
                should_launch = True
                self.last_restart = current_time
            else:
                try:
                    if not self.browser.is_connected():
                        should_launch = True
                except Exception as e:
                    print(f"Browser connection check failed ({e}). Treating as disconnected.")
                    should_launch = True
            
            if should_launch:
                if self.browser:
                    print("Closing stale browser instance...")
                    try:
                        # Use a short timeout to avoid hanging on a broken connection
                        await asyncio.wait_for(self.browser.close(), timeout=1.0)
                    except:
                        pass
                    self.browser = None
                
                browser_endpoint = settings.BROWSER_WS_ENDPOINT.strip()
                connect_type = settings.BROWSER_CONNECT_TYPE.strip().lower()

                if browser_endpoint:
                    print("Connecting to remote Chromium instance...")
                else:
                    print("Launching new Chromium instance...")

                try:
                    if browser_endpoint:
                        if connect_type == "playwright":
                            self.browser = await self.playwright.chromium.connect(browser_endpoint)
                        else:
                            self.browser = await self.playwright.chromium.connect_over_cdp(browser_endpoint)
                    else:
                        self.browser = await self.playwright.chromium.launch(
                            headless=settings.HEADLESS,
                            args=[
                                "--no-sandbox",
                                "--disable-setuid-sandbox",
                                "--disable-dev-shm-usage",
                                "--disable-gpu",
                                "--no-zygote",
                                "--disable-features=IsolateOrigins,site-per-process",
                            ]
                        )
                    # IMPORTANT: Clear stale contexts and pages when global browser is replaced
                    # Any existing context object is bound to the old browser instance
                    self.contexts.clear()
                    self.pages.clear()
                    print("Global browser instance ready")
                except Exception as launch_err:
                    err_str = str(launch_err).lower()
                    if any(x in err_str for x in ["closed", "not connected", "handler is closed", "connection closed"]):
                        print("Playwright driver is dead. Resetting Playwright service...")
                        try:
                            await self.playwright.stop()
                        except:
                            pass
                        self.playwright = None
                        self.browser = None
                        raise RuntimeError(
                            "Chromium failed to launch/connect after Playwright started. "
                            "On FastAPI Cloud, local Chromium needs Linux system libraries that "
                            "cannot be installed without root. Configure BROWSER_WS_ENDPOINT for "
                            "a remote browser, or deploy with the Dockerfile on a container host."
                        ) from launch_err
                    else:
                        raise launch_err

        except Exception as e:
            # If we reach here, something is fundamentally wrong. 
            # If it's a closed handler, we should ensure next call starts fresh.
            if any(x in str(e).lower() for x in ["closed", "not connected", "handler is closed"]):
                self.playwright = None
                self.browser = None
            raise


    async def get_context(self, reservation_id: int) -> BrowserContext:
        """Returns or creates a specific context for a reservation."""
        async with self._lock:
            await self._ensure_browser_internal()

            if reservation_id in self.contexts:
                context = self.contexts[reservation_id]
                try:
                    # Check if browser is still connected AND this context belongs to the CURRENT browser instance
                    if not self.browser.is_connected() or context.browser != self.browser:
                         raise Exception("Context is stale or browser reloaded")
                    return context
                except Exception as e:
                    print(f"[{reservation_id}] Existing context stale ({e}). Cleaning up...")
                    await self.close_reservation_context_internal(reservation_id)
                    # No need to call _ensure_browser_internal again here as it's called at top of get_context

            print(f"[{reservation_id}] Calling playwright new_context...")
            try:
                ua = random.choice(self.user_agents)
                context = await self.browser.new_context(
                    user_agent=ua,
                    viewport={'width': 1280, 'height': 800}
                )
                print(f"[{reservation_id}] new_context created successfully")
                await context.route("**/*", self._handle_route)
                
                # No warm-up needed, FastChecker handles first request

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
