import asyncio
from playwright.async_api import async_playwright

async def run():
    async with async_playwright() as p:
        print("Launching...")
        browser = await p.chromium.launch()
        print("Creating context...")
        context = await browser.new_context()
        print("Creating page...")
        page = await context.new_page()
        print("Navigating...")
        await page.goto("https://google.com")
        print("Done.")
        await browser.close()

asyncio.run(run())
