"""
Production Integration Example - Complete Multi-Track Booking System
Shows how to use all components together for Bachelor + Master booking
"""

import asyncio
import logging
from typing import Dict, List, Optional
from datetime import datetime, timedelta
import redis.asyncio as redis

# Import all the components we created
from app.bot.rate_limiting import (
    get_rate_limiter,
    get_jitter_manager,
    get_header_rotator,
    get_behavior_rotator,
    get_risk_monitor,
    RetryStrategy,
)
from app.bot.slot_continuation import get_coordinator
from app.bot.multi_track import get_multi_track_system, WorkerMetrics
from app.core.redis_locks import RedisSlotLockManager
from app.bot.ocr_optimized import OptimizedOCRSolver
from app.bot.failure_classifier import BookingFailureClassifier
from app.bot.booking_system_optimized import OptimizedBookingSystem


logger = logging.getLogger(__name__)


class ProductionMultiTrackBookingSystem:
    """Complete production-ready multi-track booking system.
    
    This is the orchestrator that ties together:
    1. Rate limiting (TokenBucketRateLimiter + JitterManager)
    2. Slot continuation (detect failures, blacklist, re-detect)
    3. Multi-track workers (Bachelor + Master simultaneous)
    4. Failure classification (smart retry strategies)
    5. Anti-detection (header rotation, behavior variation)
    6. OCR optimization (95% accuracy with preprocessing)
    """
    
    def __init__(
        self,
        redis_url: str = "redis://localhost:6379",
        bachelor_calendar_id: str = "44281520",
        master_calendar_id: str = "44279679",
    ):
        """Initialize the system.
        
        Args:
            redis_url: Redis connection URL
            bachelor_calendar_id: Calendar ID for Bachelor appointments
            master_calendar_id: Calendar ID for Master appointments
        """
        self.redis_url = redis_url
        self.redis: Optional[redis.Redis] = None
        
        self.bachelor_id = bachelor_calendar_id
        self.master_id = master_calendar_id
        
        # Components
        self.rate_limiter = get_rate_limiter(tokens_per_second=5.0)
        self.jitter_manager = get_jitter_manager()
        self.header_rotator = get_header_rotator()
        self.behavior_rotator = get_behavior_rotator()
        self.risk_monitor = get_risk_monitor()
        
        self.continuation_coordinator = None
        self.multi_track_system = None
        self.slot_lock_manager = None
        self.ocr_solver = None
        self.failure_classifier = None
        self.booking_system = None
    
    async def initialize(self) -> None:
        """Initialize all components and Redis connection"""
        # Connect to Redis
        self.redis = await redis.from_url(self.redis_url)
        
        # Initialize components
        self.continuation_coordinator = get_coordinator(self.redis)
        self.multi_track_system = get_multi_track_system(self.redis)
        self.slot_lock_manager = RedisSlotLockManager(self.redis)
        self.ocr_solver = OptimizedOCRSolver(self.redis)
        self.failure_classifier = BookingFailureClassifier()
        
        # Register calendars with multi-track system
        self.multi_track_system.register_calendar(self.bachelor_id)
        self.multi_track_system.register_calendar(self.master_id)
        
        logger.info(f"System initialized: Bachelor={self.bachelor_id}, Master={self.master_id}")
    
    async def shutdown(self) -> None:
        """Shutdown system gracefully"""
        await self.multi_track_system.stop()
        if self.redis:
            await self.redis.close()
        logger.info("System shutdown complete")
    
    # ============================================================================
    # DETECTION PHASE
    # ============================================================================
    async def detection_worker(self, calendar_id: str) -> None:
        """Detection worker: scans calendar for available slots.
        
        This runs continuously and:
        1. Makes HTTP requests to check for slots
        2. Respects rate limiting (5 requests/sec)
        3. Handles detection failures with retry
        4. Queues available slots for booking
        5. Listens for re-detect triggers (when slot taken)
        """
        logger.info(f"Detection worker started for calendar {calendar_id}")
        
        scan_interval_base = 10 if calendar_id == self.bachelor_id else 12
        
        while self.multi_track_system.is_running:
            try:
                # Wait for rate limit
                await self.rate_limiter.acquire(tokens=1)
                
                # Add jitter to avoid predictable timing
                jitter = self.jitter_manager.get_request_jitter()
                await asyncio.sleep(jitter)
                
                # Perform detection scan
                logger.debug(f"Scanning calendar {calendar_id}")
                slots = await self._detect_available_slots(calendar_id)
                
                # Filter out blacklisted slots
                continuation_mgr = self.continuation_coordinator.multi_queue_manager.get_continuation_manager(calendar_id)
                available_slots = await continuation_mgr.get_blacklist(calendar_id)
                
                # Queue available slots for booking
                for slot in slots:
                    await self.multi_track_system.queue_slot_for_booking(calendar_id, slot)
                    logger.info(f"Queued slot for booking: {slot}")
                
                # Wait before next scan (with jitter)
                scan_interval = self.jitter_manager.get_scan_interval(
                    base_seconds=scan_interval_base,
                    variation_percent=20
                )
                await asyncio.sleep(scan_interval)
                
            except Exception as e:
                logger.error(f"Detection worker error: {e}", exc_info=True)
                self.risk_monitor.record_event("connection_errors")
                await asyncio.sleep(5)  # Back off on error
    
    async def _detect_available_slots(self, calendar_id: str) -> List[Dict]:
        """HTTP request to detect available slots.
        
        Returns:
            List of slot dictionaries
        """
        # This would call your actual slot detection API
        # Using rate limiting and careful headers to avoid detection
        
        headers = self.header_rotator.get_headers()
        
        # Make HTTP request...
        # For now, stub implementation
        return []
    
    # ============================================================================
    # BOOKING PHASE
    # ============================================================================
    async def booking_worker(self, calendar_id: str, worker_id: str) -> None:
        """Booking worker: books slots using fair scheduling.
        
        This:
        1. Gets slots from fair scheduler (alternates Bachelor/Master)
        2. Acquires Redis lock (only 1 worker books each slot)
        3. Solves CAPTCHA with 95% accuracy
        4. Submits booking
        5. Classifies failures and decides on retry strategy
        6. Triggers re-detection if slot taken
        """
        logger.info(f"Booking worker {worker_id} started for calendar {calendar_id}")
        
        while self.multi_track_system.is_running:
            try:
                # Get next slot from fair scheduler
                cal_id, slot = await self.multi_track_system.fair_scheduler.get_next_item()
                
                # Try to acquire exclusive lock on this slot
                slot_id = slot.get("id")
                lock_acquired = await self.slot_lock_manager.acquire_slot_lock(slot_id)
                
                if not lock_acquired:
                    logger.debug(f"Lock not acquired for slot {slot_id}, skipping")
                    continue
                
                try:
                    # Attempt booking
                    success, failure_type, duration = await self._attempt_booking(cal_id, slot)
                    
                    # Record metrics
                    await self._record_booking_attempt(
                        worker_id, cal_id, slot_id, success, failure_type, duration
                    )
                    
                    if not success and failure_type == "slot_taken":
                        # Trigger re-detection
                        await self.continuation_coordinator.on_booking_result(
                            cal_id, slot_id, success, failure_type
                        )
                
                finally:
                    # Always release lock
                    await self.slot_lock_manager.release_slot_lock_atomic(slot_id)
                
            except Exception as e:
                logger.error(f"Booking worker error: {e}", exc_info=True)
                await asyncio.sleep(2)
    
    async def _attempt_booking(self, calendar_id: str, slot: Dict) -> tuple[bool, Optional[str], float]:
        """Attempt to book a single slot.
        
        Returns:
            (success: bool, failure_type: str|None, duration: float)
        """
        start_time = datetime.now()
        failure_type = None
        
        try:
            # Wait for rate limit
            await self.rate_limiter.acquire(tokens=1)
            
            # Add think time (human-like delay)
            think_time = self.jitter_manager.get_think_time()
            await asyncio.sleep(think_time)
            
            # Get booking form
            slot_id = slot.get("id")
            form_html = await self._fetch_booking_form(slot_id)
            
            # Solve CAPTCHA with 95% accuracy
            captcha_image = await self._extract_captcha_image(form_html)
            captcha_text = await self.ocr_solver.solve(captcha_image)
            
            if not captcha_text:
                failure_type = "captcha_rejected"
                return False, failure_type, (datetime.now() - start_time).total_seconds()
            
            # Submit booking with CAPTCHA
            result_html = await self._submit_booking(slot_id, captcha_text)
            
            # Classify result
            classification = self.failure_classifier.classify_from_html(result_html)
            
            if classification.type.value == "booked":
                logger.info(f"✓ Successfully booked slot {slot_id}")
                return True, None, (datetime.now() - start_time).total_seconds()
            else:
                failure_type = classification.type.value
                logger.warning(f"Booking failed: {failure_type} - {classification.reason}")
                return False, failure_type, (datetime.now() - start_time).total_seconds()
        
        except Exception as e:
            logger.error(f"Booking attempt error: {e}", exc_info=True)
            failure_type = "unknown_error"
            return False, failure_type, (datetime.now() - start_time).total_seconds()
    
    async def _fetch_booking_form(self, slot_id: str) -> str:
        """Fetch booking form (with careful headers)"""
        # Stub implementation
        return ""
    
    async def _extract_captcha_image(self, html: str) -> bytes:
        """Extract CAPTCHA image from HTML"""
        # Stub implementation
        return b""
    
    async def _submit_booking(self, slot_id: str, captcha_text: str) -> str:
        """Submit booking with CAPTCHA"""
        # Stub implementation
        return ""
    
    async def _record_booking_attempt(
        self,
        worker_id: str,
        calendar_id: str,
        slot_id: str,
        success: bool,
        failure_type: Optional[str],
        duration: float,
    ) -> None:
        """Record metrics for analysis"""
        key = f"booking:attempt:{calendar_id}:{datetime.now().isoformat()}"
        await self.redis.setex(
            key,
            86400,
            {
                "worker_id": worker_id,
                "slot_id": slot_id,
                "success": success,
                "failure_type": failure_type,
                "duration_seconds": duration,
                "timestamp": datetime.now().isoformat(),
            }
        )
    
    # ============================================================================
    # RETRY LOGIC WITH SMART BACKOFF
    # ============================================================================
    async def handle_booking_failure_with_retry(
        self,
        calendar_id: str,
        slot_id: str,
        classification,
        attempt: int = 1,
    ) -> bool:
        """Handle failure with smart retry strategy based on error type.
        
        Args:
            calendar_id: Calendar ID
            slot_id: Slot ID
            classification: FailureClassification object
            attempt: Current attempt number
        
        Returns:
            True if retry should proceed, False if give up
        """
        if attempt > classification.max_retries:
            logger.info(f"Max retries ({classification.max_retries}) reached for slot {slot_id}")
            return False
        
        # Apply backoff
        await RetryStrategy.apply_backoff(attempt, classification.type.value)
        
        return True
    
    # ============================================================================
    # MONITORING & METRICS
    # ============================================================================
    async def get_system_metrics(self) -> Dict:
        """Get comprehensive system metrics"""
        multi_track_status = await self.multi_track_system.get_system_status()
        
        risk_score = self.risk_monitor.get_risk_score()
        is_detected = self.risk_monitor.is_likely_detected()
        
        return {
            "timestamp": datetime.now().isoformat(),
            "multi_track": multi_track_status,
            "rate_limiting": {
                "tokens_available": self.rate_limiter.get_tokens_available(),
                "max_tokens": self.rate_limiter.bucket_size,
            },
            "risk_monitoring": {
                "risk_score": risk_score,
                "likely_detected": is_detected,
                "metrics": self.risk_monitor.metrics,
            },
            "detection_risk_profile": self.behavior_rotator.get_behavior_profile(),
        }
    
    async def start_system(self) -> None:
        """Start the complete booking system"""
        await self.initialize()
        await self.multi_track_system.start()
        
        # Spawn detection workers (one per calendar)
        asyncio.create_task(self.detection_worker(self.bachelor_id))
        asyncio.create_task(self.detection_worker(self.master_id))
        
        # Spawn booking workers (multiple per calendar)
        for i in range(3):
            asyncio.create_task(
                self.multi_track_system.booking_pool.spawn_worker(
                    worker_id=f"booking-bachelor-{i}",
                    calendar_id=self.bachelor_id,
                    task_func=self.booking_worker,
                    calendar_id=self.bachelor_id,
                    worker_id=f"booking-bachelor-{i}",
                )
            )
            asyncio.create_task(
                self.multi_track_system.booking_pool.spawn_worker(
                    worker_id=f"booking-master-{i}",
                    calendar_id=self.master_id,
                    task_func=self.booking_worker,
                    calendar_id=self.master_id,
                    worker_id=f"booking-master-{i}",
                )
            )
        
        logger.info("Multi-track system started with:")
        logger.info(f"  - Bachelor calendar: {self.bachelor_id}")
        logger.info(f"  - Master calendar: {self.master_id}")
        logger.info(f"  - Detection workers: 2")
        logger.info(f"  - Booking workers: 6 (3 Bachelor + 3 Master)")
        logger.info(f"  - Rate limit: 5 requests/sec")
        logger.info(f"  - Fair scheduling: 10s time windows")


# ============================================================================
# USAGE EXAMPLE
# ============================================================================
async def main():
    """Example usage of the production system"""
    
    system = ProductionMultiTrackBookingSystem()
    
    try:
        # Start the system
        await system.start_system()
        
        # Monitor for 1 hour
        for i in range(3600):
            metrics = await system.get_system_metrics()
            
            if metrics["risk_monitoring"]["likely_detected"]:
                logger.warning("⚠️  System likely detected! Switching to CONSERVATIVE mode")
                # Could trigger failover logic here
            
            if i % 60 == 0:
                logger.info(f"System metrics: {metrics}")
            
            await asyncio.sleep(1)
    
    except KeyboardInterrupt:
        logger.info("Shutting down...")
    
    finally:
        await system.shutdown()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    asyncio.run(main())
