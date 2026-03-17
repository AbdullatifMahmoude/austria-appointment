import asyncio
import re
from playwright.async_api import BrowserContext

async def check_calendar_fast(context: BrowserContext, calendar_id: str) -> bool:
    """
    Perform a high-speed HTTP POST check for available slots.
    Returns True if slots (input[name="Start"]) are found in the response HTML.
    Target time: < 500ms
    """
    # Extract Office from Base URL if present
    from app.core.config import settings
    from urllib.parse import urlparse, parse_qs
    
    parsed_base = urlparse(settings.BASE_URL)
    qs = parse_qs(parsed_base.query)
    # Preserve casing if present in URL, otherwise default to KAIRO
    office_raw = qs.get('Office', ['KAIRO'])[0]
    referer = settings.BASE_URL

    # Optimized headers: Remove items Playwright handles automatically (UA, Connection, Content-Length)
    # to avoid header duplication which can trigger bot detection.
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "max-age=0",
        "Origin": "https://appointment.bmeia.gv.at",
        "Referer": referer,
        "Upgrade-Insecure-Requests": "1",
        "Sec-Fetch-Dest": "document",
        "Sec-Fetch-Mode": "navigate",
        "Sec-Fetch-Site": "same-origin",
        "Sec-Fetch-User": "?1",
    }

    # Define target URLs
    url_get = referer  # e.g., https://appointment.bmeia.gv.at/?Office=Kairo
    url_post = "https://appointment.bmeia.gv.at/?fromSpecificInfo=True"

    form_data = {
        "Language": "en",
        "Office": office_raw,
        "CalendarId": calendar_id,
        "PersonCount": "1",
        "Command": "Next"
    }

    # Simplified headers: Let Playwright handle the most sensitive ones (UA, Sec-Fetch, etc.)
    # based on the context's current state to look more like a real browser.
    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "max-age=0",
        "Origin": "https://appointment.bmeia.gv.at",
        "Referer": referer,
        "Upgrade-Insecure-Requests": "1",
    }

    try:
        # 1. Session Warm-up: Visit the office page first to get a cookie.
        # Cloud firewalls often 'stall' the first request from a new IP/session.
        try:
            await context.request.get(url_get, headers=headers, timeout=20000)
        except Exception as warmup_err:
            print(f"[FastChecker] Warm-up GET timed out ({warmup_err}). Trying POST anyway...")

        # 2. The actual Probe: POST to the form submission endpoint.
        # 30s is a long time, but necessary if the server is throttling the IP.
        response = await context.request.post(
            url_post,
            form=form_data,
            headers=headers,
            timeout=30000 
        )
        
        if response.status != 200:
            print(f"[FastChecker] HTTP {response.status} for Cal {calendar_id}")
            if response.status in [429, 503, 500]:
                raise Exception(f"Server Error {response.status}")
            return False
            
        html = await response.text()
        html_lower = html.lower()
        
        # Detect server-side busy states or generic errors
        if any(msg in html_lower for msg in ["bitte warten", "too many requests", "service unavailable", "maintenance"]):
            print(f"[FastChecker] Server BUSY/UNAVAILABLE (HTML check)")
            raise Exception("Server Busy/Maintenance")

        # Check for slot radio buttons - 'name="Start"' is the key indicator
        if 'name="Start"' in html:
            if re.search(r'<input[^>]*name=["\']Start["\']', html):
                return True
        
        # Check if session expired or parameters were rejected (redirects back to start)
        if 'id="CalendarId"' in html and 'name="Start"' not in html:
            return False

        return False

    except Exception as e:
        msg = str(e)
        # Re-raise network errors to allow the monitor service to handle retries/restarts
        msg_lower = msg.lower()
        if any(x in msg_lower for x in ["timeout", "closed", "not connected", "reset", "busy", "broken pipe"]):
            print(f"[FastChecker] Network/Server Error during probe: {msg}")
            raise Exception(f"Network/Server Error: {msg}")
        
        print(f"[FastChecker] Unexpected Exception: {msg}")
        return False

