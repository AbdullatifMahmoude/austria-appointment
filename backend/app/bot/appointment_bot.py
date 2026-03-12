import functools
import re
import asyncio
import sys
import gc
import cv2
from pathlib import Path

# Limit OpenCV threads globally to prevent thread exhaustion
cv2.setNumThreads(1)
from typing import Optional, Callable
from playwright.async_api import async_playwright

# Add the ddddocr directory to sys.path so we can import it
# exactly like the reference script does.
# The reference script does: sys.path.insert(0, str(Path(__file__).parent))
# then: import ddddocr   →  which picks up the LOCAL ddddocr package.
# That package's __init__.py exports OCREngine as DdddOcr.
# However, the reference script actually uses OCR.classification() via the core.py
# DdddOcr class. Since __init__.py maps to OCREngine which has .predict(),
# and core.py has the original .classification(), we need to pick the right one.
#
# Looking at the reference: OCR = ddddocr.DdddOcr() then OCR.predict(img_bytes)
# And __init__.py exports OCREngine as DdddOcr, which HAS .predict()
# So the reference script IS using the OCREngine via the __init__.py export.
import app.bot.ddddocr as ddddocr

print = functools.partial(print, flush=True)

# Single shared OCR instance (as in the reference script)
OCR = ddddocr.DdddOcr()


class AppointmentBot:
    """
    Async version of the reference appointment booking script.
    Each bot instance gets its OWN browser, so multiple people
    can be processed concurrently with separate browser instances.
    """

    def __init__(self, headless: bool = True, browser=None, person_label: str = "Bot"):
        self.headless = headless
        self.browser = browser
        self.person_label = person_label
        self.context = None
        self.page = None
        self.own_browser = False

    # ── lifecycle ──────────────────────────────────────────────

    async def init(self):
        """Create a new context and page with resource blocking for maximum RAM efficiency."""
        if not self.browser:
            from playwright.async_api import async_playwright
            self.playwright = await async_playwright().start()
            self.browser = await self.playwright.chromium.launch(
                headless=self.headless,
                args=[
                    "--no-sandbox",
                    "--disable-dev-shm-usage",
                    "--disable-gpu",
                    "--disable-setuid-sandbox",
                    "--no-first-run",
                    "--no-zygote",
                    "--single-process",  # Reduces overhead in single-browser mode
                    "--disable-extensions",
                    "--disable-component-update",
                    "--disable-features=Translate,OptimizationHints,MediaRouter",
                ],
            )
            self.own_browser = True

        # Create context with a generic user agent and reduced viewport
        self.context = await self.browser.new_context(
            viewport={'width': 1280, 'height': 800},
            user_agent="Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36"
        )
        
        self.page = await self.context.new_page()

        # ── Resource Interception (Performance Engineer's Secret) ──
        # Block everything EXCEPT the HTML and Captcha images
        async def intercept_route(route):
            resource_type = route.request.resource_type
            url = route.request.url.lower()
            
            # Allow: document (HTML), xhr/fetch (API), and specifically the Captcha image
            if resource_type in ["document", "xhr", "fetch", "script"]:
                await route.continue_()
            elif resource_type == "image" and ("captcha" in url or "logo" in url):
                await route.continue_()
            else:
                # Block fonts, stylesheets, media, and other images
                await route.abort()

        await self.page.route("**/*", intercept_route)

    async def close(self):
        """Clean up context and force garbage collection."""
        if self.page:
            try: await self.page.close()
            except: pass
        if self.context:
            try: await self.context.close()
            except: pass
            
        if self.browser and self.own_browser:
            try:
                await self.browser.close()
            except Exception:
                pass
        
        # Explicitly clear references to help GC
        self.page = None
        self.context = None
        
        # Manually trigger garbage collection (crucial for long-running bots)
        gc.collect()

    # ── captcha solver  (matches reference script exactly) ────

    async def solve_captcha(self) -> bool:
        """
        Solve captcha and type it in.  Returns True if OCR produced text.
        Matches the reference script's solve_captcha() 1-to-1.
        """
        try:
            await self.page.wait_for_selector(
                "#Captcha_CaptchaImage", state="visible", timeout=10000
            )
            await asyncio.sleep(1)

            img_el = self.page.locator("#Captcha_CaptchaImage")
            img_bytes = await img_el.screenshot()

            # OCR — uses predict() exactly like the reference script
            text = OCR.predict(img_bytes)
            text = re.sub(r"[^A-Za-z0-9]", "", text)

            if not text:
                print(f"[{self.person_label}]    OCR returned empty")
                return False

            print(f"[{self.person_label}]    OCR: {text}")

            # Clear and type (BotDetect JS transforms case via keyup)
            captcha_input = self.page.locator("#CaptchaText")
            await captcha_input.fill("")
            await captcha_input.click()
            await self.page.keyboard.type(text, delay=50)

            transformed = await captcha_input.input_value()
            print(f"[{self.person_label}]    Transformed: {transformed}")
            return True

        except Exception as e:
            print(f"[{self.person_label}]    Captcha solve error: {e}")
            return False

    # ── check calendar  (matches reference script exactly) ────

    async def check_calendar(self, base_url: str, calendar_id: str) -> bool:
        """
        Navigate to the calendar and check for available slots.
        Optimized for the Cairo office with manual progression.
        """
        try:
            # Step 1: Navigate to the base URL
            for attempt in range(3):
                try:
                    # 'commit' is the fastest wait state; we'll handle the rest manually
                    await self.page.goto(base_url, timeout=60000, wait_until="commit")
                    # Wait for the dropdown specifically
                    await self.page.wait_for_selector("#CalendarId", timeout=30000)
                    break
                except Exception as e:
                    if attempt == 2: raise
                    print(f"[{self.person_label}] Page access attempt {attempt + 1} failed, retrying...")
                    await asyncio.sleep(5)

            # Step 2: Select the calendar
            await self.page.select_option("#CalendarId", calendar_id)
            await asyncio.sleep(2)

            # Step 3: Progressive navigation (3 "Next" clicks)
            # The site is slow; we wait up to 60s for the button in each step.
            for step in range(1, 4):
                try:
                    next_btn = self.page.locator('input[type="submit"][value="Next"]')
                    await next_btn.wait_for(state="visible", timeout=60000)
                    
                    # Breath and Click
                    await asyncio.sleep(2)
                    await next_btn.click(no_wait_after=True)
                    
                    # Manual wait for the next page's markers
                    if step < 3:
                        # After click 1: Wait for "Number of persons" or just let it breath
                        # After click 2: Wait for "Information" text or just let it breath
                        await asyncio.sleep(5) 
                except Exception as e:
                    print(f"[{self.person_label}] Step {step} navigation issue: {e}")
                    # Try once more if we lose the button
                    continue

            # Step 4: Final verification and slot check
            # Give the calendar plenty of time to render its table
            await asyncio.sleep(5)
            
            radios = self.page.locator('input[name="Start"]')
            count = await radios.count()
            
            if count > 0:
                print(f"[{self.person_label}] Appointment FOUND")
                return True

            print(f"[{self.person_label}] No appointments")
            return False

        except Exception as e:
            print(f"[{self.person_label}] Check calendar error: {e}")
            return False

    # ── fill form  (matches reference script exactly) ─────────

    async def fill_form(self, user_data: dict):
        """
        Fill the appointment form exactly like the reference script.
        Uses page.fill() for text fields and page.select_option() for dropdowns.
        """
        await self.page.fill("#Lastname", user_data.get("lastname", ""))
        await self.page.fill("#Firstname", user_data.get("firstname", ""))
        await self.page.fill("#DateOfBirth", user_data.get("date_of_birth", ""))
        await self.page.fill("#TraveldocumentNumber", user_data.get("traveldocument_number", ""))
        await self.page.select_option("#Sex", user_data.get("sex", ""))
        await self.page.fill("#Street", user_data.get("street", ""))
        await self.page.fill("#Postcode", user_data.get("postcode", ""))
        await self.page.fill("#City", user_data.get("city", ""))
        await self.page.select_option("#Country", user_data.get("country", ""))
        await self.page.fill("#Telephone", user_data.get("telephone", ""))
        await self.page.fill("#Email", user_data.get("email", ""))
        await self.page.fill("#LastnameAtBirth", user_data.get("lastname_at_birth", ""))
        await self.page.select_option("#NationalityAtBirth", user_data.get("nationality_at_birth", ""))
        await self.page.select_option("#CountryOfBirth", user_data.get("country_of_birth", ""))
        await self.page.fill("#PlaceOfBirth", user_data.get("place_of_birth", ""))
        await self.page.select_option("#NationalityForApplication", user_data.get("nationality_for_application", ""))
        await self.page.fill("#TraveldocumentDateOfIssue", user_data.get("traveldocument_date_of_issue", ""))
        await self.page.fill("#TraveldocumentValidUntil", user_data.get("traveldocument_valid_until", ""))
        await self.page.select_option("#TraveldocumentIssuingAuthority", user_data.get("traveldocument_issuing_authority", ""))
        await self.page.check("#DSGVOAccepted")

    # ── book appointment  (matches reference script exactly) ──

    async def book_appointment(
        self,
        user_data: dict,
        max_attempts: int = 50,
        progress_callback: Optional[Callable] = None,
    ) -> dict:
        """
        Try to book appointment.  Mirrors the reference script's book_appointment().
        Returns: {"success": bool, "message": str, "details": dict}
        """
        result = {"success": False, "message": "", "details": {}}

        try:
            # Select first available slot
            radios = self.page.locator('input[name="Start"]')
            await radios.first.check()
            await self.page.click('input[value="Next"]')

            # Wait for appointment form to load with captcha
            await self.page.wait_for_load_state("networkidle")
            await self.page.wait_for_selector(
                "#Captcha_CaptchaImage", state="visible", timeout=15000
            )
            # Give BotDetect JS time to compute proof-of-work
            await asyncio.sleep(3)

            # Fill the form
            await self.fill_form(user_data)

            for attempt in range(max_attempts):
                msg = f"\n── Attempt {attempt + 1}/{max_attempts} ──"
                print(msg)
                if progress_callback:
                    await progress_callback(
                        "captcha_attempt",
                        {"attempt": attempt + 1, "max": max_attempts},
                    )

                if await self.solve_captcha():
                    await self.page.click('input[value="Next"]')
                    await self.page.wait_for_load_state("networkidle")
                    await asyncio.sleep(2)

                    # Check if we left the captcha page (success!)
                    if not await self.page.locator("#CaptchaText").is_visible():
                        print("\n" + "=" * 50)
                        print("APPOINTMENT BOOKED SUCCESSFULLY!")
                        print("=" * 50)
                        result["success"] = True
                        result["message"] = "Appointment booked successfully!"

                        # Try to get confirmation details
                        try:
                            confirmation = await self.page.locator(
                                ".confirmation-code, .reference-number"
                            ).inner_text()
                            result["details"]["confirmation_code"] = confirmation
                        except Exception:
                            pass

                        return result

                    # Check if captcha was accepted but other errors exist
                    captcha_err = self.page.locator(
                        "span[data-valmsg-for='CaptchaText'].field-validation-error"
                    )
                    if await captcha_err.count() == 0:
                        print("    CAPTCHA ACCEPTED! But form has other errors:")
                        result["message"] = "Captcha accepted but form has other errors"
                        try:
                            summary = await self.page.locator(
                                "div.validation-summary-errors"
                            ).inner_text()
                            print(f"    {summary}")
                            result["details"]["errors"] = summary
                        except Exception:
                            pass
                        return result

                    print(f"[{self.person_label}]    Captcha rejected")
                    if progress_callback:
                        await progress_callback(
                            "captcha_rejected", {"attempt": attempt + 1}
                        )

                # Reload captcha for next attempt
                reload_btn = self.page.locator("#Captcha_ReloadLink")
                if await reload_btn.count() > 0:
                    await reload_btn.click()
                    await asyncio.sleep(2)
                    await self.page.wait_for_selector(
                        "#Captcha_CaptchaImage", state="visible", timeout=10000
                    )
                    await asyncio.sleep(1)

            result["message"] = f"Failed after {max_attempts} attempts"
            return result

        except Exception as e:
            result["message"] = f"Error: {str(e)}"
            return result

    # ── monitor person  (matches reference script's main loop) ──

    async def monitor_person(
        self,
        base_url: str,
        calendar_ids: list,
        user_data: dict,
        status_callback: Optional[Callable] = None,
    ) -> dict:
        """
        Check all calendars for a person and try to book if found.
        Mirrors the reference script's main() loop for one iteration.
        """
        for calendar_id in calendar_ids:
            print(f"\n[{self.person_label}] Checking reservation: {calendar_id}")
            if status_callback:
                await status_callback("checking", {"calendar_id": calendar_id})

            try:
                found = await self.check_calendar(base_url, calendar_id)

                if found:
                    if status_callback:
                        await status_callback("found", {"calendar_id": calendar_id})

                    book_result = await self.book_appointment(
                        user_data, progress_callback=status_callback
                    )

                    book_result["calendar_id"] = calendar_id
                    return book_result

            except Exception as e:
                import traceback
                traceback.print_exc()
                print(f"[{self.person_label}] Error on calendar {calendar_id}: {e}")

        return {
            "success": False,
            "message": "No appointments available",
            "checked_calendars": calendar_ids,
        }