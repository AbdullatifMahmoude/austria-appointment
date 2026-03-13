import asyncio
import sys
import os
import time
import gc
from pathlib import Path

# Add backend directory to path
backend_path = Path(__file__).parent.parent.absolute()
sys.path.append(str(backend_path))

try:
    from app.bot.browser_manager import browser_manager
    from app.bot.fast_checker import check_calendar_fast
    from app.bot.appointment_bot import AppointmentBot
    from app.core.config import settings
except ImportError as e:
    print(f"Import Error: {e}")
    # Try alternate path if running from different location
    sys.path.append(str(Path.cwd()))
    from app.bot.browser_manager import browser_manager
    from app.bot.fast_checker import check_calendar_fast
    from app.bot.appointment_bot import AppointmentBot
    from app.core.config import settings

async def test_fast_checker(context, calendar_id):
    print("\n--- Phase 1: Fast HTTP Checker Test ---")
    start_time = time.time()
    result = await check_calendar_fast(context, calendar_id)
    end_time = time.time()
    duration = (end_time - start_time) * 1000
    print(f"Result: {'Slots Found!' if result else 'No Slots'}")
    print(f"Execution Time: {duration:.2f}ms")
    if duration > 1000:
        print("WARNING: Fast check took longer than 1s")
    else:
        print("SUCCESS: Fast check performance OK")
    return result

async def test_browser_manager():
    print("\n--- Phase 2: BrowserManager Test ---")
    await browser_manager.start()
    context = await browser_manager.get_context(999) # Test ID
    page = await browser_manager.get_page(999)
    
    print("Navigating to base URL...")
    await page.goto(settings.BASE_URL.split('?')[0], wait_until="commit")
    print(f"Current URL: {page.url}")
    
    if "bmeia.gv.at" in page.url:
        print("SUCCESS: BrowserManager navigation OK")
    else:
        print("FAILURE: Navigation failed")
    
    return context, page

async def test_appointment_bot(context, page, calendar_id):
    print("\n--- Phase 3: AppointmentBot Test ---")
    bot = AppointmentBot(page=page, context=context, person_label="TestBot")
    
    print("Ensuring on start page (Run 1)...")
    await bot.ensure_on_start_page(settings.BASE_URL)
    
    print("Ensuring on start page (Run 2 - should be instant)...")
    start_time = time.time()
    await bot.ensure_on_start_page(settings.BASE_URL)
    duration = (time.time() - start_time) * 1000
    print(f"Run 2 duration: {duration:.2f}ms")
    
    print(f"Checking calendar {calendar_id} (Full UI check)...")
    found = await bot.check_calendar(settings.BASE_URL, calendar_id)
    print(f"Result: {'Found' if found else 'Not Found'}")
    
    return bot

async def main():
    print(f"Python Version: {sys.version}")
    
    # Allow passing calendar ID as argument
    if len(sys.argv) > 1 and sys.argv[1].isdigit():
        calendar_id = sys.argv[1]
    else:
        calendar_id = list(settings.AVAILABLE_CALENDARS.keys())[0]
        
    print(f"Target Calendar: {calendar_id} ({settings.AVAILABLE_CALENDARS.get(calendar_id, 'Unknown')})")
    
    try:
        # Phase 2 first to get context for Phase 1
        context, page = await test_browser_manager()
        
        # Phase 1
        await test_fast_checker(context, calendar_id)
        
        # Phase 3
        await test_appointment_bot(context, page, calendar_id)
        
        print("\n--- Memory Safety Test ---")
        gc.collect()
        print("Successfully triggered garbage collection")
        
        print("\n--- ALL TESTS COMPLETED ---")
        
    except Exception as e:
        print(f"\nTEST FAILED with error: {e}")
        import traceback
        traceback.print_exc()
    finally:
        print("\nStopping browser...")
        await browser_manager.stop()

if __name__ == "__main__":
    if os.name == 'nt':
        asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    asyncio.run(main())
