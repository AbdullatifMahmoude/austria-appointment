import asyncio
import sys
from pathlib import Path
from playwright.async_api import async_playwright

async def debug_fast_checker(calendar_id):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        context = await browser.new_context()
        
        url = "https://appointment.bmeia.gv.at/?fromSpecificInfo=True"
        form_data = {
            "Language": "en",
            "Office": "KAIRO",
            "CalendarId": calendar_id,
            "PersonCount": "1",
            "Command": "Next"
        }
        
        print(f"Testing POST to {url} with ID {calendar_id}...")
        response = await context.request.post(url, form=form_data)
        html = await response.text()
        
        print(f"Status: {response.status}")
        print(f"Length: {len(html)}")
        
        # Look for calendar indicators
        if 'name="Start"' in html:
            print("FOUND: input[name='Start'] exists!")
        else:
            print("NOT FOUND: input[name='Start'] missing.")
            
        # Check for error messages or step indicators
        if "Number of persons" in html:
            print("Reached Step 2 (Number of persons)")
        if "Information" in html:
            print("Reached Step 3 (Information)")
        if "Appointment search" in html:
            print("Reached Appointment search page (Step 4?)")
        
        # Save HTML for inspection
        with open(f"debug_{calendar_id}.html", "w", encoding="utf-8") as f:
            f.write(html)
        print(f"HTML saved to debug_{calendar_id}.html")
        
        await browser.close()

if __name__ == "__main__":
    cid = sys.argv[1] if len(sys.argv) > 1 else "20950851"
    asyncio.run(debug_fast_checker(cid))
