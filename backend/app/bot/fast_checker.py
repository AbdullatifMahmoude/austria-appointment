import asyncio
import re
from playwright.async_api import BrowserContext

from typing import Union

async def check_calendar_fast(context: BrowserContext, calendar_id: str, reservation_id: int = 0, deep_probe: bool = False) -> Union[bool, dict]:
    """
    Perform a high-speed HTTP POST check for available slots.
    Returns the successful POST data dict if slots are found, otherwise False.

    Target time: < 500ms
    """
    res_prefix = f"[{reservation_id}] " if reservation_id else ""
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

    from datetime import datetime, timedelta

    # 1. Calculate Mondays for "Deep Probing" (Current week + next 3 weeks)
    # The embassy system uses 'Monday' as a pagination parameter.
    # By probing future Mondays, we can see slots before the UI shows a "Next" button.
    now = datetime.now()
    # Find current Monday (0=Mon, ..., 6=Sun)
    prev_monday = now - timedelta(days=now.weekday())
    
    scan_weeks = []
    for i in range(4): # Check 4 weeks total
        m_date = prev_monday + timedelta(weeks=i)
        # Format: M/D/YYYY 12:00:00 AM
        scan_weeks.append(m_date.strftime("%m/%d/%Y 12:00:00 AM").replace("/0", "/"))
    
    # Clean up leading zeros in Month/Day as ASP.NET sometimes expects literal match
    # Example: 03/16/2026 -> 3/16/2026
    formatted_weeks = []
    for w in scan_weeks:
        parts = w.split('/')
        m = parts[0].lstrip('0')
        d = parts[1].lstrip('0')
        formatted_weeks.append(f"{m}/{d}/{parts[2]}")

    try:
        # 2. Session Warm-up: Only GET if we don't have cookies yet.
        # This significantly reduces network hits and speeds up cycles on server.
        cookies = await context.cookies()
        has_session = any(c['name'] == 'ASP.NET_SessionId' for c in cookies)
        
        if not has_session:
            print(f"{res_prefix}[FastChecker] No existing session found. Warming up...")
            try:
                await context.request.get(url_get, headers=headers, timeout=15000)
            except Exception as warmup_err:
                warmup_msg = str(warmup_err).lower()
                print(f"{res_prefix}[FastChecker] Warm-up GET timed out ({warmup_err}). Trying POST anyway...")
                if any(x in warmup_msg for x in ["closed", "reset", "not connected"]):
                    await asyncio.sleep(1)
        
        # 3. Perform Deep Probe across multiple weeks
        if deep_probe:
            print(f"{res_prefix}[FastChecker] Triggering DEEP PROBE (Scanning 4 weeks ahead)")

        for i, monday_str in enumerate(formatted_weeks):
            # print(f"{res_prefix}[FastChecker] Probing week {i} ({monday_str})")
            
            # Add Monday parameter to form data to 'jump' to future weeks
            probe_data = form_data.copy()
            probe_data["Monday"] = monday_str
            
            response = await context.request.post(
                url_post,
                form=probe_data,
                headers=headers,
                timeout=30000 
            )
            
            if response.status != 200:
                print(f"{res_prefix}[FastChecker] HTTP {response.status} for Cal {calendar_id} (Week {i})")
                if response.status in [429, 503, 500]:
                    raise Exception(f"Server Error {response.status}")
                continue # Try next week
                
            html = await response.text()
            html_lower = html.lower()
            
            # Detect server-side busy states or generic errors
            if any(msg in html_lower for msg in ["bitte warten", "too many requests", "service unavailable", "maintenance"]):
                print(f"{res_prefix}[FastChecker] Server BUSY/UNAVAILABLE (HTML check)")
                raise Exception("Server Busy/Maintenance")

            # Check for slot radio buttons - 'name="Start"' is the key indicator
            if 'name="Start"' in html:
                if re.search(r'<input[^>]*name=["\']Start["\']', html):
                    print(f"{res_prefix}[FastChecker] SLOT DETECTED in week {i} ({monday_str}) for Cal {calendar_id}!")
                    return probe_data
            
            # If we see the calendar but no slots, and it's the current week, just continue to next week
            if 'id="CalendarId"' in html:
                # If we are NOT doing a deep probe, stop after the first week (current week)
                if not deep_probe:
                    break
                continue
            
            # If we don't even see the calendar, something is wrong with the session
            print(f"{res_prefix}[FastChecker] Session lost or unexpected HTML in Week {i}")
            return False

        return False

    except Exception as e:
        msg = str(e)
        msg_lower = msg.lower()
        if any(x in msg_lower for x in ["timeout", "closed", "not connected", "reset", "busy", "broken pipe"]):
            raise Exception(f"Network/Server Error: {msg}")
        
        print(f"{res_prefix}[FastChecker] Unexpected Exception: {msg}")
        return False

