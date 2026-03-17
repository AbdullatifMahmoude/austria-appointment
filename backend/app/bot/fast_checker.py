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

    url = "https://appointment.bmeia.gv.at/?fromSpecificInfo=True"
    form_data = {
        "Language": "en",
        "Office": office_raw,
        "CalendarId": calendar_id,
        "PersonCount": "1",
        "Command": "Next"
    }

    try:
        # Use context.request for a lightweight HTTP request
        response = await context.request.post(
            url,
            form=form_data,
            headers=headers,
            timeout=20000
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

        # Check for slot radio buttons
        if 'name="Start"' in html:
            if re.search(r'<input[^>]*name=["\']Start["\']', html):
                return True
        
        # Check if we were redirected to the start page (means session expired or invalid params)
        if 'id="CalendarId"' in html and 'name="Start"' not in html:
            # We are back at the start, no slots here
            return False

        return False

    except Exception as e:
        msg = str(e)
        # If it's a known connection/timeout error, re-raise to trigger monitor's retry/recovery
        msg_lower = msg.lower()
        if any(x in msg_lower for x in ["timeout", "closed", "not connected", "reset", "busy", "broken pipe"]):
            raise Exception(f"Network/Server Error: {msg}")
        
        print(f"[FastChecker] Unexpected Exception: {msg}")
        return False

