"""
Optimized async booking system with distributed workers.
Separate slot detection from booking to maximize throughput.
"""

import asyncio
import json
import time
import random
import functools
from typing import Optional, Dict, List, Callable
from datetime import datetime

from app.core.redis_locks import RedisSlotLockManagerStrict
from app.bot.failure_classifier import BookingFailureClassifier, FailureType
from app.bot.ocr_optimized import get_optimized_ocr


print = functools.partial(print, flush=True)


class OptimizedBookingWorker:
    """Single booking worker with pre-warmed page for ultra-fast bookings"""
    
    def __init__(
        self,
        worker_id: str,
        browser_context,
        base_url: str,
        redis_lock_mgr: RedisSlotLockManagerStrict
    ):
        self.worker_id = worker_id
        self.context = browser_context
        self.base_url = base_url
        self.redis_lock_mgr = redis_lock_mgr
        self.ocr_solver = get_optimized_ocr(redis_lock_mgr.redis)
        
        self.page = None
        self.is_ready = False
        self.stats = {
            "bookings_attempted": 0,
            "bookings_succeeded": 0,
            "captcha_retries": 0,
            "total_latency_ms": 0,
        }
    
    async def pre_warm_page(self):
        """Pre-load page once, reuse for all bookings"""
        if self.is_ready:
            return
        
        print(f"[Worker {self.worker_id}] Pre-warming page...")
        
        self.page = await self.context.new_page()
        
        # Block heavy resources
        await self.page.route("**/*", self._route_handler)
        
        # Navigate and wait for readiness
        try:
            await self.page.goto(self.base_url, wait_until="domcontentloaded", timeout=15000)
            await self.page.wait_for_selector("#CaptchaText", timeout=5000)
            self.is_ready = True
            print(f"[Worker {self.worker_id}] Page ready!")
        except Exception as e:
            print(f"[Worker {self.worker_id}] Pre-warm failed: {e}")
            self.is_ready = False
    
    @staticmethod
    def _route_handler(route):
        """Block heavy resources to speed up page load"""
        resource_type = route.request.resource_type
        
        # Allow: html, javascript, json, fetch, document
        # Block: images, fonts, stylesheets, media
        if resource_type in ["image", "font", "stylesheet", "media"]:
            route.abort()
        else:
            route.continue_()
    
    async def book_slot_fast(
        self,
        slot_data: dict,
        user_data: dict,
        calendar_id: str,
        monday_str: str
    ) -> Dict:
        """
        Book a slot with pre-warmed page.
        Target latency: 2-3 seconds total.
        """
        start_time = time.time()
        self.stats["bookings_attempted"] += 1
        
        try:
            # Acquire Redis lock
            lock_acquired = self.redis_lock_mgr.acquire_slot_lock(
                calendar_id, monday_str, self.worker_id, ttl_seconds=3
            )
            
            if not lock_acquired:
                print(f"[Worker {self.worker_id}] Slot locked by another worker")
                return {
                    "success": False,
                    "reason": "slot_locked",
                    "latency_ms": int((time.time() - start_time) * 1000)
                }
            
            print(f"[Worker {self.worker_id}] LOCK ACQUIRED for {calendar_id}/{monday_str}")
            
            # Ensure page is ready
            if not self.is_ready:
                await self.pre_warm_page()
            
            # Inject slot data via JS (faster than form filling)
            await self._inject_slot_data(slot_data, user_data)
            
            # Solve CAPTCHA with retries
            max_captcha_retries = 10
            for attempt in range(max_captcha_retries):
                success = await self._solve_captcha_and_submit()
                
                if success:
                    self.stats["bookings_succeeded"] += 1
                    latency = int((time.time() - start_time) * 1000)
                    self.stats["total_latency_ms"] += latency
                    
                    print(f"[Worker {self.worker_id}] ✓ BOOKED in {latency}ms")
                    return {
                        "success": True,
                        "reason": "booked",
                        "latency_ms": latency,
                        "captcha_attempts": attempt + 1
                    }
                
                self.stats["captcha_retries"] += 1
                
                if attempt < max_captcha_retries - 1:
                    await asyncio.sleep(0.1)  # Fast retry
            
            # All CAPTCHA retries exhausted
            return {
                "success": False,
                "reason": "captcha_failed",
                "latency_ms": int((time.time() - start_time) * 1000),
                "captcha_attempts": max_captcha_retries
            }
        
        except Exception as e:
            print(f"[Worker {self.worker_id}] Booking error: {e}")
            return {
                "success": False,
                "reason": "exception",
                "error": str(e),
                "latency_ms": int((time.time() - start_time) * 1000)
            }
        
        finally:
            # Always release lock
            self.redis_lock_mgr.release_slot_lock_atomic(
                calendar_id, monday_str, self.worker_id
            )
    
    async def _inject_slot_data(self, slot_data: dict, user_data: dict):
        """Inject slot selection via direct JS (faster than form interaction)"""
        
        # Direct form injection
        js_inject = f"""
        (function() {{
            const form = document.createElement('form');
            form.method = 'POST';
            form.action = '/?fromSpecificInfo=True';
            
            const data = {json.dumps(slot_data)};
            for (const key in data) {{
                const input = document.createElement('input');
                input.type = 'hidden';
                input.name = key;
                input.value = data[key];
                form.appendChild(input);
            }}
            
            document.body.appendChild(form);
            form.submit();
        }})();
        """
        
        try:
            await self.page.evaluate(js_inject)
            
            # Wait for CAPTCHA to appear
            await asyncio.wait_for(
                self.page.wait_for_selector("#Captcha_CaptchaImage"),
                timeout=5.0
            )
        except asyncio.TimeoutError:
            print(f"[Worker {self.worker_id}] Timeout waiting for CAPTCHA")
            raise
    
    async def _solve_captcha_and_submit(self) -> bool:
        """Solve CAPTCHA and submit form"""
        
        try:
            # Screenshot CAPTCHA image
            img_el = self.page.locator("#Captcha_CaptchaImage").first
            await img_el.wait_for(state="visible", timeout=3000)
            
            img_bytes = await img_el.screenshot()
            
            # Solve with OCR
            text, success = await self.ocr_solver.solve(img_bytes)
            
            if not success or not text:
                print(f"[Worker {self.worker_id}] OCR failed")
                
                # Reload CAPTCHA for next retry
                await self._reload_captcha()
                return False
            
            # Type CAPTCHA text
            captcha_input = self.page.locator("#CaptchaText")
            await captcha_input.fill("")
            await captcha_input.type(text.upper(), delay=30)
            
            # Submit
            await self.page.click('input[value="Next"]')
            
            # Wait for response
            await asyncio.sleep(1.0)
            
            # Check if we're still on CAPTCHA page
            if await self.page.locator("#CaptchaText").is_visible(timeout=1000):
                # Still on CAPTCHA page = submission failed or CAPTCHA rejected
                print(f"[Worker {self.worker_id}] CAPTCHA rejected, reload and retry")
                await self._reload_captcha()
                return False
            
            # Success! Left CAPTCHA page
            print(f"[Worker {self.worker_id}] ✓ CAPTCHA accepted!")
            return True
        
        except Exception as e:
            print(f"[Worker {self.worker_id}] CAPTCHA solve error: {e}")
            await self._reload_captcha()
            return False
    
    async def _reload_captcha(self):
        """Reload CAPTCHA image for retry"""
        try:
            reload_btn = self.page.locator("#Captcha_ReloadLink")
            if await reload_btn.count() > 0:
                await reload_btn.click(force=True)
                await asyncio.sleep(0.5)
                await self.page.wait_for_selector("#Captcha_CaptchaImage", timeout=3000)
        except:
            pass
    
    def get_stats(self) -> dict:
        """Get worker statistics"""
        return {
            "worker_id": self.worker_id,
            "bookings_attempted": self.stats["bookings_attempted"],
            "bookings_succeeded": self.stats["bookings_succeeded"],
            "success_rate": f"{(self.stats['bookings_succeeded'] / max(1, self.stats['bookings_attempted']) * 100):.1f}%",
            "total_captcha_retries": self.stats["captcha_retries"],
            "avg_latency_ms": int(self.stats["total_latency_ms"] / max(1, self.stats["bookings_succeeded"])),
        }


class OptimizedBookingSystem:
    """Coordinated system with slot detection and booking workers"""
    
    def __init__(
        self,
        redis_url: str,
        browser_context,
        base_url: str,
        num_booking_workers: int = 3
    ):
        self.redis_lock_mgr = RedisSlotLockManagerStrict(redis_url)
        self.browser_context = browser_context
        self.base_url = base_url
        self.num_workers = num_booking_workers
        
        self.slot_queue = asyncio.Queue()  # Slots waiting to be booked
        self.booking_workers: List[OptimizedBookingWorker] = []
        self.classifier = BookingFailureClassifier()
    
    async def initialize(self):
        """Start up all workers"""
        print("[BookingSystem] Initializing...")
        
        for i in range(self.num_workers):
            worker = OptimizedBookingWorker(
                worker_id=f"worker_{i}",
                browser_context=self.browser_context,
                base_url=self.base_url,
                redis_lock_mgr=self.redis_lock_mgr
            )
            
            await worker.pre_warm_page()
            self.booking_workers.append(worker)
        
        print(f"[BookingSystem] ✓ Initialized {self.num_workers} workers")
    
    async def queue_slot_for_booking(
        self,
        slot_data: dict,
        user_data: dict,
        calendar_id: str,
        monday_str: str
    ):
        """Add a detected slot to the booking queue"""
        
        slot_key = f"slot:{calendar_id}:{monday_str}"
        
        # Deduplicate: only queue once per slot per worker pool
        if not self.redis_lock_mgr.register_slot_detection(calendar_id, monday_str, "system"):
            print(f"[BookingSystem] Slot {slot_key} already queued (skip)")
            return
        
        await self.slot_queue.put({
            "slot_data": slot_data,
            "user_data": user_data,
            "calendar_id": calendar_id,
            "monday_str": monday_str
        })
        
        print(f"[BookingSystem] Queued: {slot_key}")
    
    async def booking_worker_loop(self, worker: OptimizedBookingWorker):
        """Main loop for a booking worker"""
        
        while True:
            try:
                # Wait for slot to book
                slot_job = await asyncio.wait_for(
                    self.slot_queue.get(),
                    timeout=60.0
                )
                
                # Book it
                result = await worker.book_slot_fast(
                    slot_job["slot_data"],
                    slot_job["user_data"],
                    slot_job["calendar_id"],
                    slot_job["monday_str"]
                )
                
                # Record metrics
                self.redis_lock_mgr.record_booking_attempt(
                    success=result.get("success", False),
                    calendar_id=slot_job["calendar_id"],
                    latency_ms=result.get("latency_ms", 0),
                    failure_type=result.get("reason")
                )
                
                print(f"[Metrics] {result}")
            
            except asyncio.TimeoutError:
                # No slots to book, idle
                await asyncio.sleep(1)
            
            except Exception as e:
                print(f"[BookingSystem] Worker {worker.worker_id} error: {e}")
                await asyncio.sleep(5)
    
    async def run_booking_workers(self):
        """Start all booking worker loops"""
        worker_tasks = [
            asyncio.create_task(self.booking_worker_loop(w))
            for w in self.booking_workers
        ]
        
        await asyncio.gather(*worker_tasks, return_exceptions=True)
    
    def get_system_stats(self) -> dict:
        """Get overall system stats"""
        return {
            "redis_stats": self.redis_lock_mgr.get_performance_stats(),
            "worker_stats": [w.get_stats() for w in self.booking_workers],
            "queue_size": self.slot_queue.qsize(),
        }
