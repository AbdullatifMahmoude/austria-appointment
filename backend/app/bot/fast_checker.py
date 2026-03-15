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
    office = qs.get('Office', ['KAIRO'])[0].upper()
    referer = settings.BASE_URL

    headers = {
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8,application/signed-exchange;v=b3;q=0.7",
        "Accept-Language": "en-US,en;q=0.9",
        "Cache-Control": "max-age=0",
        "Connection": "keep-alive",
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
        "Office": office,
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
            print(f"[FastChecker] Error: Status {response.status}")
            # If server is busy or rate-limiting, we raise to trigger backoff
            if response.status in [429, 503, 500]:
                raise Exception(f"Server returned {response.status}")
            return False
            
        html = await response.text()
        
        # Check for specific "error" or "busy" messages in HTML that aren't slots
        if "bitte warten" in html.lower() or "too many requests" in html.lower():
            print("[FastChecker] Server reported BUSY or OVERLOADED")
            raise Exception("Server Busy")

        # Check if the "Start" input (radio button for slots) exists in the HTML
        if 'name="Start"' in html:
            if re.search(r'<input[^>]*name=["\']Start["\']', html):
                return True
        
        return False

    except Exception as e:
        # If it's a closed handler or connection error, raise it so monitor.py can handle/restart browser
        msg_lower = str(e).lower()
        if any(msg in msg_lower for msg in ["closed", "not connected", "connection closed", "broken pipe", "reset", "timeout", "busy"]):
            raise
        print(f"[FastChecker] Exception: {e}")
        return False
