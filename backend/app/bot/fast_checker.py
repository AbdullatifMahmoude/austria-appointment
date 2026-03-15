import asyncio
import re
from playwright.async_api import BrowserContext

async def check_calendar_fast(context: BrowserContext, calendar_id: str) -> bool:
    """
    Perform a high-speed HTTP POST check for available slots.
    Returns True if slots (input[name="Start"]) are found in the response HTML.
    Target time: < 500ms
    """
    url = "https://appointment.bmeia.gv.at/?fromSpecificInfo=True"
    
    form_data = {
        "Language": "en",
        "Office": "KAIRO",
        "CalendarId": calendar_id,
        "PersonCount": "1",
        "Command": "Next"
    }

    try:
        # Use context.request for a lightweight HTTP request that shares context state
        response = await context.request.post(
            url,
            form=form_data,
            timeout=10000
        )
        
        if response.status != 200:
            print(f"[FastChecker] Error: Status {response.status}")
            return False
            
        html = await response.text()
        
        # Check if the "Start" input (radio button for slots) exists in the HTML
        if 'name="Start"' in html or 'input[name="Start"]' in html:
            # More precise check using regex if needed, but 'name="Start"' is usually sufficient
            if re.search(r'<input[^>]*name=["\']Start["\']', html):
                return True
        
        return False

    except Exception as e:
        # If it's a closed handler or connection error, raise it so monitor.py can handle/restart browser
        if any(msg in str(e).lower() for msg in ["closed", "not connected", "connection closed", "broken pipe"]):
            raise
        print(f"[FastChecker] Exception: {e}")
        return False
