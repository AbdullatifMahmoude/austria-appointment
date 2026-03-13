import asyncio
import sys
import time
from playwright.async_api import async_playwright

async def debug_multi_step_fast(calendar_id):
    async with async_playwright() as p:
        browser = await p.chromium.launch(headless=True)
        # Use a persistent context if possible, or just a fresh one
        context = await browser.new_context()
        
        url_base = "https://appointment.bmeia.gv.at/?Office=Kairo"
        url_post = "https://appointment.bmeia.gv.at/?fromSpecificInfo=True"
        
        print(f"Step 1: GET {url_base} to init session...")
        await context.request.get(url_base)
        
        form_data = {
            "Language": "en",
            "Office": "KAIRO",
            "CalendarId": calendar_id,
            "PersonCount": "1",
            "Command": "Next"
        }
        
        print(f"Step 2: POST to {url_post} with ID {calendar_id}...")
        start_time = time.time()
        response = await context.request.post(url_post, form=form_data)
        html = await response.text()
        end_time = time.time()
        
        print(f"Status: {response.status}")
        print(f"Time: {(end_time - start_time)*1000:.2f}ms")
        
        if 'name="Start"' in html:
            print("SUCCESS: Slots found in Step 2!")
        else:
            print("Step 2 failed to show slots. Checking if we are on Step 2 or 3...")
            if "Number of persons" in html:
                print("We are on 'Number of persons' page. Needs another Next.")
                # Try one more POST for Step 2 -> Step 3
                response = await context.request.post(url_post, form={"Command": "Next"})
                html = await response.text()
                if "Information" in html:
                    print("We are on 'Information' page. Needs another Next.")
                    # Try one more POST for Step 3 -> Step 4
                    response = await context.request.post(url_post, form={"Command": "Next"})
                    html = await response.text()
                    if 'name="Start"' in html:
                        print("SUCCESS: Slots found in Step 4!")
            
        if 'name="Start"' in html:
            print("FINAL RESULT: SLOTS FOUND")
        else:
            print("FINAL RESULT: NO SLOTS FOUND")
            
        with open(f"debug_multi_{calendar_id}.html", "w", encoding="utf-8") as f:
            f.write(html)
            
        await browser.close()

if __name__ == "__main__":
    cid = sys.argv[1] if len(sys.argv) > 1 else "20950851"
    asyncio.run(debug_multi_step_fast(cid))
