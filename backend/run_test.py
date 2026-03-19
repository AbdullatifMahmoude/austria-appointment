import sys
import asyncio
from app.bot.fast_checker import check_calendar_fast
from playwright.async_api import async_playwright

async def test():
    async with async_playwright() as p:
        browser = await p.chromium.launch()
        context = await browser.new_context()
        print("--- Testing Shallow Probe ---")
        res = await check_calendar_fast(context, "44281520", reservation_id=99, deep_probe=False)
        print(f"Shallow Result: {res}")
        
        print("--- Testing Deep Probe ---")
        res2 = await check_calendar_fast(context, "44281520", reservation_id=99, deep_probe=True)
        print(f"Deep Result: {res2}")
        
        await browser.close()
        
if __name__ == "__main__":
    if sys.platform == 'win32':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(test())
