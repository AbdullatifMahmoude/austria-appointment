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
import json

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
from app.bot.ocr_optimized import OptimizedOCRSolver

print = functools.partial(print, flush=True)

_OCR_instance = None

def get_ocr():
    global _OCR_instance
    if _OCR_instance is None:
        print("Initializing optimized OCR engine with preprocessing (95% accuracy)...")
        _OCR_instance = OptimizedOCRSolver(redis_client=None)
    return _OCR_instance


class AppointmentBot:
    """
    Async version of the reference appointment booking script.
    Each bot instance gets its OWN browser, so multiple people
    can be processed concurrently with separate browser instances.
    """
    def __init__(self, page=None, context=None, person_label: str = "Bot"):
        self.page = page
        self.context = context
        self.person_label = person_label

    # ── lifecycle ──────────────────────────────────────────────

    async def init(self):
        """Initial check to ensure page is ready."""
        if not self.page:
            raise ValueError("Page must be provided to AppointmentBot via BrowserManager")
        
        # Resource blocking is now handled by BrowserManager's context routing

    async def close(self):
        """No-op as BrowserManager manages the lifecycle of the page and context."""
        pass

    async def ensure_on_start_page(self, base_url: str):
        """Ensure we are at the start page, navigating or reloading as needed."""
        try:
            current_url = self.page.url
            if base_url.split('?')[0] in current_url:
                # If we are already on the site, try to reload if we are not on the start page
                if not await self.page.locator("#CalendarId").is_visible():
                    print(f"[{self.person_label}] Not on start page, returning to base...")
                    await self.page.goto(base_url, wait_until="commit")
                
                # If still not visible, go to base_url
                if not await self.page.locator("#CalendarId").is_visible(timeout=5000):
                    await self.page.goto(base_url, wait_until="commit")
            else:
                await self.page.goto(base_url, wait_until="commit")
            
            await self.page.wait_for_selector("#CalendarId", timeout=30000)
        except Exception as e:
            print(f"[{self.person_label}] Failed to ensure start page: {e}")
            # Force navigation as fallback
            await self.page.goto(base_url, wait_until="commit")
            await self.page.wait_for_selector("#CalendarId", timeout=30000)
        
        gc.collect()

    # ── captcha solver (ONE ATTEMPT PER IMAGE) ────

    async def _wait_for_captcha_image_loaded(self, previous_src: str = None, timeout: float = 8.0) -> bool:
        """
        Wait until the CAPTCHA image element is visible AND its src has stabilised
        (i.e. the browser finished fetching the new image).
        If previous_src is provided, also wait until the src has actually changed.
        Returns True if a fresh, usable image is ready.
        """
        img_el = self.page.locator("#Captcha_CaptchaImage").first
        deadline = asyncio.get_event_loop().time() + timeout

        while asyncio.get_event_loop().time() < deadline:
            try:
                await img_el.wait_for(state="visible", timeout=3000)
            except Exception:
                await asyncio.sleep(0.3)
                continue

            # Check naturalWidth via JS – 0 means the image hasn't loaded yet
            try:
                loaded = await self.page.evaluate(
                    "() => { const el = document.getElementById('Captcha_CaptchaImage'); "
                    "return el ? el.naturalWidth > 0 : false; }"
                )
            except Exception:
                loaded = False

            if not loaded:
                await asyncio.sleep(0.3)
                continue

            # If we have a reference src, make sure the image has actually changed
            if previous_src:
                try:
                    current_src = await img_el.get_attribute("src")
                except Exception:
                    current_src = None
                if current_src and current_src == previous_src:
                    await asyncio.sleep(0.3)
                    continue

            return True

        return False

    async def solve_captcha(self) -> dict:
        """
        Solve captcha once. If confidence is low, request new CAPTCHA.
        Returns: {"success": bool, "confidence": float, "text": str or None}
        
        Strategy:
        - Attempt OCR once per CAPTCHA image
        - Return confidence score
        - On failure: Let calling code request fresh CAPTCHA
        - Do NOT retry same image - generates bot detection patterns
        """
        result = {"success": False, "confidence": 0.0, "text": None}
        
        try:
            img_el = self.page.locator("#Captcha_CaptchaImage").first
            
            # Wait until the image is genuinely loaded (naturalWidth > 0)
            ready = await self._wait_for_captcha_image_loaded(timeout=10.0)
            if not ready:
                print(f"[{self.person_label}] Captcha image did not load in time")
                return result

            img_bytes = await img_el.screenshot()
            
            if len(img_bytes) < 500:
                print(f"[{self.person_label}] Image too small ({len(img_bytes)}B) - possibly blank")
                return result

            # ONE OCR ATTEMPT
            ocr_solver = get_ocr()
            text, success, confidence = await ocr_solver.solve(img_bytes)

            if not success or not text:
                print(f"[{self.person_label}]    OCR failed - request new CAPTCHA")
                return result
            
            # Block placeholder misreads
            if len(text) > 10 or "retype" in text.lower():
                print(f"[{self.person_label}]    Placeholder detected - request new CAPTCHA")
                return result

            # Type the OCR result
            captcha_input = self.page.locator("#CaptchaText")
            await captcha_input.fill("")
            await asyncio.sleep(0.15)
            await captcha_input.click()
            await asyncio.sleep(0.15)
            # Type with slower delay for better input registration (Ensure uppercase)
            await self.page.keyboard.type(text.upper(), delay=80)
            await asyncio.sleep(0.3)
            
            # Verify input
            captured = await captcha_input.input_value()
            if not captured:
                print(f"[{self.person_label}]    Input failed - request new CAPTCHA")
                return result
            
            print(f"[{self.person_label}]    OCR: {text} | Captured: {captured} | Confidence: {confidence:.2f}")
            
            result["success"] = True
            result["confidence"] = confidence
            result["text"] = text
            return result

        except Exception as e:
            print(f"[{self.person_label}]    Solve error: {e}")
            return result
    
    async def request_new_captcha(self) -> bool:
        """
        Request a fresh CAPTCHA from the server.
        Clicks the reload link to get a new CAPTCHA image.
        Returns True if successful, False otherwise.
        """
        try:
            img_el = self.page.locator("#Captcha_CaptchaImage")
            try:
                original_src = await img_el.get_attribute("src")
            except Exception:
                original_src = None
            
            reload_link = self.page.locator("#Captcha_ReloadLink")
            
            if await reload_link.count() > 0:
                print(f"[{self.person_label}]    Clicking reload link...")
                await reload_link.click()

                # Wait until the image is genuinely replaced and fully loaded
                ready = await self._wait_for_captcha_image_loaded(
                    previous_src=original_src, timeout=8.0
                )
                if ready:
                    print(f"[{self.person_label}]    Fresh CAPTCHA loaded")
                    return True
                else:
                    print(f"[{self.person_label}]    Timeout waiting for new CAPTCHA image")
                    return False
            else:
                print(f"[{self.person_label}]    Reload link not found!")
                return False
                
        except Exception as e:
            print(f"[{self.person_label}]    CAPTCHA refresh error: {e}")
            return False

    # ── check calendar  (matches reference script exactly) ────

    async def check_calendar(self, base_url: str, calendar_id: str) -> bool:
        """
        Navigate to the calendar and check for available slots.
        Optimized for the Cairo office with manual progression.
        """
        try:
            # Step 1: Ensure we are on the start page
            await self.ensure_on_start_page(base_url)

            # Step 2: Select the calendar
            await self.page.select_option("#CalendarId", calendar_id)
            await asyncio.sleep(2)

            # Step 3: Adaptive navigation (click "Next" until slots appear)
            # The site structure varies by office; we click Next until input[name="Start"] is visible.
            for step in range(1, 6): # Max 5 steps
                # Check if slots are already here
                if await self.page.locator('input[name="Start"]').count() > 0:
                    print(f"[{self.person_label}] reached slots at step {step-1}")
                    break
                
                try:
                    next_btn = self.page.locator('input[type="submit"][value="Next"]')
                    if await next_btn.is_visible(timeout=30000):
                        # Breath and Click
                        await asyncio.sleep(2)
                        await next_btn.click(no_wait_after=True)
                        # Manual wait for the next page's markers
                        await asyncio.sleep(4) 
                    else:
                        # No more Next buttons, check if we arrived
                        if await self.page.locator('input[name="Start"]').count() > 0:
                             break
                        print(f"[{self.person_label}] No more Next buttons found at step {step}")
                        break
                except Exception as e:
                    print(f"[{self.person_label}] Step {step} navigation issue: {e}")
                    # Check if we arrived despite the error
                    if await self.page.locator('input[name="Start"]').count() > 0:
                        break
                    continue

            # Step 4: Final verification and slot check
            # Give the calendar time to render its table (increased for reliability)
            try:
                await self.page.locator('input[name="Start"]').first.wait_for(state="visible", timeout=10000)
            except:
                print(f"[{self.person_label}] Wait for slots timed out, checking any presence...")
                await asyncio.sleep(2)
            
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

    def _reformat_date(self, date_str: str) -> str:
        """Convert DD/MM/YYYY (stored in DB) to M/D/YYYY (expected by site)."""
        if not date_str or "/" not in date_str:
            return date_str
        parts = date_str.split("/")
        if len(parts) == 3:
            # Swap day and month, and remove leading zeros for extra compatibility
            d = parts[0].lstrip("0")
            m = parts[1].lstrip("0")
            y = parts[2]
            return f"{m}/{d}/{y}"
        return date_str

    async def fill_form(self, user_data: dict):
        """
        Fill the appointment form extremely fast using a single injected JS script.
        This bypasses the Python <-> Browser IPC overhead of filling 18 fields sequentially.
        """
        dob = self._reformat_date(user_data.get("date_of_birth", ""))
        issue_date = self._reformat_date(user_data.get("traveldocument_date_of_issue", ""))
        expiry_date = self._reformat_date(user_data.get("traveldocument_valid_until", ""))

        js_data = {
            "Lastname": user_data.get("lastname", ""),
            "Firstname": user_data.get("firstname", ""),
            "DateOfBirth": dob,
            "TraveldocumentNumber": user_data.get("traveldocument_number", ""),
            "Sex": user_data.get("sex", ""),
            "Street": user_data.get("street", ""),
            "Postcode": user_data.get("postcode", ""),
            "City": user_data.get("city", ""),
            "Country": user_data.get("country", ""),
            "Telephone": user_data.get("telephone", ""),
            "Email": user_data.get("email", ""),
            "LastnameAtBirth": user_data.get("lastname_at_birth", ""),
            "NationalityAtBirth": user_data.get("nationality_at_birth", ""),
            "CountryOfBirth": user_data.get("country_of_birth", ""),
            "PlaceOfBirth": user_data.get("place_of_birth", ""),
            "NationalityForApplication": user_data.get("nationality_for_application", ""),
            "TraveldocumentDateOfIssue": issue_date,
            "TraveldocumentValidUntil": expiry_date,
            "TraveldocumentIssuingAuthority": user_data.get("traveldocument_issuing_authority", "")
        }

        # Injecting values simultaneously
        inject_js = """
        (data) => {
            for (const [id, value] of Object.entries(data)) {
                if (!value) continue;
                const el = document.getElementById(id);
                if (el) {
                    el.value = value;
                    // Trigger events so ASP.NET/frontend frameworks know the value changed
                    el.dispatchEvent(new Event('input', { bubbles: true }));
                    el.dispatchEvent(new Event('change', { bubbles: true }));
                }
            }
            
            // Handle the checkbox specifically
            const checkbox = document.getElementById("DSGVOAccepted");
            if (checkbox && !checkbox.checked) {
                checkbox.checked = true;
                checkbox.dispatchEvent(new Event('change', { bubbles: true }));
            }
        }
        """
        await self.page.evaluate(inject_js, js_data)

    # ── book appointment  (matches reference script exactly) ──

    async def book_appointment(
        self,
        user_data: dict,
        max_attempts: int = 8,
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
            await self.page.wait_for_selector(
                "#Captcha_CaptchaImage", state="visible", timeout=15000
            )
            # Give BotDetect JS time to initialize and render the first image
            await asyncio.sleep(1.0)

            # Capture src BEFORE filling the form. fill_form() fires change/input
            # events on all 18 fields which causes BotDetect to silently refresh
            # the CAPTCHA image. Without tracking the old src we would OCR the
            # stale/transitioning image on attempt 1 and always fail.
            img_el_pre = self.page.locator("#Captcha_CaptchaImage").first
            try:
                pre_fill_src = await img_el_pre.get_attribute("src")
            except Exception:
                pre_fill_src = None

            # Fill the form
            await self.fill_form(user_data)

            # Wait for BotDetect to deliver the post-fill refreshed CAPTCHA image
            await self._wait_for_captcha_image_loaded(previous_src=pre_fill_src, timeout=6.0)

            for attempt in range(max_attempts):
                try:
                    msg = f"\n── Attempt {attempt + 1}/{max_attempts} ──"
                    print(msg)
                    if progress_callback:
                        await progress_callback(
                            "captcha_attempt",
                            {"attempt": attempt + 1, "max": max_attempts},
                        )

                    solve_result = await self.solve_captcha()
                    
                    if not solve_result["success"]:
                        # OCR failed - request fresh CAPTCHA for next attempt
                        print(f"[{self.person_label}]    Requesting fresh CAPTCHA...")
                        if not await self.request_new_captcha():
                            # Fallback: use reload link
                            reload_btn = self.page.locator("#Captcha_ReloadLink")
                            if await reload_btn.count() > 0:
                                print(f"[{self.person_label}]    Using reload button...")
                                await reload_btn.click(force=True)
                                await asyncio.sleep(1)
                        continue  # Try next CAPTCHA
                    
                    # OCR succeeded - submit the form
                    confidence = solve_result.get("confidence", 0.5)
                    print(f"[{self.person_label}]    Submitting (confidence: {confidence:.2f})...")
                    
                    await self.page.click('input[value="Next"]')
                    await self.page.wait_for_load_state("domcontentloaded")
                    await asyncio.sleep(0.3)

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
                        page_text = ""
                        try:
                            page_text = await self.page.evaluate("document.body.innerText")
                            if "allocated otherwise" in page_text:
                                print(f"[{self.person_label}] Slot was taken by someone else during booking!")
                                result["message"] = "Slot taken by someone else"
                                result["details"]["errors"] = "Slot taken"
                                return result
                        except Exception:
                            pass

                        print("    CAPTCHA ACCEPTED! But form has other errors:")
                        result["message"] = "Captcha accepted but form has other errors"
                        try:
                            errors = await self.page.locator(".field-validation-error, .validation-summary-errors").all_inner_texts()
                            error_msgs = [e.strip() for e in errors if e.strip()]
                            summary = " | ".join(error_msgs) if error_msgs else ""
                            
                            if not summary:
                                if not page_text:
                                    page_text = await self.page.evaluate("document.body.innerText")
                                lines = [line.strip() for line in page_text.split('\n') if line.strip()]
                                summary = "Unknown error. Page snippet: " + " | ".join(lines[:20])
                            else:
                                summary = f"Validation Error: {summary}"
                                
                            print(f"    {summary}")
                            result["details"]["errors"] = summary
                        except Exception as e:
                            print(f"    Failed to read errors: {e}")
                            result["details"]["errors"] = "Failed to extract errors"
                        return result

                    print(f"[{self.person_label}]    Captcha rejected")
                    if progress_callback:
                        await progress_callback(
                            "captcha_rejected", {"attempt": attempt + 1}
                        )
                    
                    # After POST-back, the server renders a brand-new CAPTCHA image.
                    # We MUST wait for it to fully load before the next OCR attempt,
                    # otherwise we screenshot a blank/loading image and get garbage (e.g. "99").
                    img_el = self.page.locator("#Captcha_CaptchaImage")
                    try:
                        old_src = await img_el.get_attribute("src")
                    except Exception:
                        old_src = None

                    # Re-apply form data (restores DSGVO checkbox etc.)
                    print(f"[{self.person_label}] Re-applying form data...")
                    await self.fill_form(user_data)

                    # Wait for the fresh CAPTCHA image (changed src + naturalWidth > 0)
                    print(f"[{self.person_label}] Waiting for new CAPTCHA image to load...")
                    await self._wait_for_captcha_image_loaded(previous_src=old_src, timeout=8.0)
                    continue
                
                except Exception as loop_err:
                    import traceback
                    traceback.print_exc()
                    print(f"[{self.person_label}] Error during attempt {attempt+1}: {loop_err}")
                    await asyncio.sleep(2)
                    continue

            result["message"] = f"Failed after {max_attempts} attempts"
            return result

        except Exception as e:
            import traceback
            traceback.print_exc()
            result["message"] = f"Error: {str(e)}"
            return result

    # ── direct booking (skip navigation via fast probe) ───────

    async def book_direct(
        self,
        base_url: str,
        calendar_id: str,
        user_data: dict,
        probe_data: dict,
        progress_callback: Optional[Callable] = None,
    ) -> dict:
        """
        Jump directly to the slot selection page by replicating the successful
        POST request submitted by FastChecker. This skips check_calendar entirely.
        """
        try:
            print(f"\n[{self.person_label}] Processing DIRECT BOOKING for Cal: {calendar_id}")
            if progress_callback:
                await progress_callback("checking", {"calendar_id": calendar_id})

            # Jump to origin extremely quickly
            try:
                await self.page.goto(base_url, wait_until="domcontentloaded", timeout=60000)
            except Exception as nav_e:
                print(f"[{self.person_label}] Warning during direct book navigation: {nav_e}. Attempting to inject anyway...")

            # Build Form injection JS
            # We inject a hidden form matching the probe data, and submit it automatically.
            js_code = f"""
            (() => {{
                const form = document.createElement('form');
                form.method = 'POST';
                form.action = '/?fromSpecificInfo=True';
                
                const data = {json.dumps(probe_data)};
                for (const key in data) {{
                    const input = document.createElement('input');
                    input.type = 'hidden';
                    input.name = key;
                    input.value = data[key];
                    form.appendChild(input);
                }}
                
                document.body.appendChild(form);
                form.submit();
            }})();
            """
            
            # Execute JS to jump directly to the target week
            await self.page.evaluate(js_code)
            
            # Wait for the slots to appear
            try:
                await self.page.wait_for_selector('input[name="Start"]', state="visible", timeout=15000)
            except:
                print(f"[{self.person_label}] Direct inject timed out waiting for slots. Aborting direct hook.")
                return {"success": False, "message": "Failed to inject direct POST hook"}

            if progress_callback:
                await progress_callback("found", {"calendar_id": calendar_id})

            book_result = await self.book_appointment(
                user_data, progress_callback=progress_callback
            )

            book_result["calendar_id"] = calendar_id
            return book_result

        except Exception as e:
            import traceback
            traceback.print_exc()
            print(f"[{self.person_label}] Error on direct book for {calendar_id}: {e}")
            return {"success": False, "message": str(e), "calendar_id": calendar_id}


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

        # Cleanup before returning
        import gc
        gc.collect()
        return {
            "success": False,
            "message": "No appointments available",
            "checked_calendars": calendar_ids,
        }