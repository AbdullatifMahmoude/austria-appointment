import sys
import asyncio
from playwright.async_api import async_playwright
from app.bot.appointment_bot import AppointmentBot

async def test_direct_book():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        context = await browser.new_context()
        page = await context.new_page()
        
        bot = AppointmentBot(page=page, context=context, person_label="Test")
        
        probe_data = {
            "Language": "en",
            "Office": "KAIRO",
            "CalendarId": "44281520",
            "PersonCount": "1",
            "Command": "Next",
            "Monday": "3/23/2026 12:00:00 AM"
        }
        
        print("Testing book_direct JS injection...")
        res = await bot.book_direct(
            "https://appointment.bmeia.gv.at/?Office=Kairo",
            "44281520",
            {},
            probe_data
        )
        print(f"Result: {res}")
        
        await browser.close()
        
if __name__ == "__main__":
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(test_direct_book())
