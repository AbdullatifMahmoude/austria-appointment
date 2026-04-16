"""
Redis client wrapper with distributed locking patterns for booking system.
Provides atomic operations to prevent race conditions.
"""

import redis
import json
import hashlib
import time
from typing import Optional, Dict, Tuple


class RedisSlotLockManager:
    """Distributed slot locking using Redis SETNX"""
    
    def __init__(self, redis_url: str = "redis://localhost:6379/0"):
        self.redis = redis.from_url(redis_url, decode_responses=True)
    
    def acquire_slot_lock(
        self,
        calendar_id: str,
        monday_str: str,
        worker_id: str,
        ttl_seconds: int = 2
    ) -> bool:
        """
        Atomically acquire exclusive lock on a booking slot.
        Only one worker can hold the lock at a time.
        
        Args:
            calendar_id: Calendar identifier (e.g., "44281520")
            monday_str: Slot date (e.g., "4/13/2026 12:00:00 AM")
            worker_id: Unique worker identifier
            ttl_seconds: Lock expiration time in seconds
        
        Returns:
            True if lock acquired, False if another worker has it
        
        Example:
            if redis_mgr.acquire_slot_lock("44281520", "4/13/2026 12:00:00 AM", "worker_1"):
                # Only we can book this slot
                result = await book_appointment()
                redis_mgr.release_slot_lock(...)
        """
        lock_key = f"lock:slot:{calendar_id}:{monday_str}"
        
        # SETNX is atomic: set value only if key doesn't exist
        was_set = self.redis.setnx(lock_key, worker_id)
        
        if was_set:
            # We got the lock - set expiration
            self.redis.expire(lock_key, ttl_seconds)
            return True
        else:
            # Another worker has the lock
            return False
    
    def release_slot_lock(self, calendar_id: str, monday_str: str, worker_id: str):
        """Release the lock (clean exit)"""
        lock_key = f"lock:slot:{calendar_id}:{monday_str}"
        
        # Only delete if we still own the lock (safety check)
        current_owner = self.redis.get(lock_key)
        if current_owner == worker_id:
            self.redis.delete(lock_key)
    
    def is_slot_locked(self, calendar_id: str, monday_str: str) -> Tuple[bool, Optional[str]]:
        """Check if slot is locked by someone else"""
        lock_key = f"lock:slot:{calendar_id}:{monday_str}"
        owner = self.redis.get(lock_key)
        return owner is not None, owner
    
    def register_slot_detection(
        self,
        calendar_id: str,
        monday_str: str,
        worker_id: str,
        ttl_seconds: int = 5
    ) -> bool:
        """
        Register a slot detection to prevent duplicate bookings.
        Ensures only ONE worker processes each detected slot.
        
        Returns:
            True if this worker's detection is registered (should proceed)
            False if another worker already detected this slot (skip)
        """
        slot_key = f"slot:detected:{calendar_id}:{monday_str}"
        was_set = self.redis.setnx(slot_key, worker_id)
        
        if was_set:
            self.redis.expire(slot_key, ttl_seconds)
        
        return was_set
    
    def cache_ocr_result(self, image_bytes: bytes, text: str, ttl_seconds: int = 300):
        """Cache OCR result by image hash"""
        img_hash = hashlib.sha256(image_bytes).hexdigest()
        cache_key = f"ocr_cache:{img_hash}"
        self.redis.setex(cache_key, ttl_seconds, text)
    
    def get_cached_ocr(self, image_bytes: bytes) -> Optional[str]:
        """Get cached OCR result"""
        img_hash = hashlib.sha256(image_bytes).hexdigest()
        return self.redis.get(f"ocr_cache:{img_hash}")
    
    def record_booking_attempt(
        self,
        success: bool,
        calendar_id: str,
        latency_ms: int,
        failure_type: Optional[str] = None
    ):
        """Record booking attempt for metrics"""
        self.redis.incr("metrics:bookings:total")
        
        if success:
            self.redis.incr("metrics:bookings:success")
            self.redis.hincrby("metrics:latency:success", calendar_id, latency_ms)
        else:
            if failure_type:
                self.redis.incr(f"metrics:bookings:{failure_type}")
                self.redis.hincrby(f"metrics:latency:{failure_type}", calendar_id, latency_ms)
    
    def get_performance_stats(self) -> dict:
        """Get current system performance"""
        total = int(self.redis.get("metrics:bookings:total") or 0)
        success = int(self.redis.get("metrics:bookings:success") or 0)
        slot_taken = int(self.redis.get("metrics:bookings:slot_taken") or 0)
        captcha_failed = int(self.redis.get("metrics:bookings:captcha_rejected") or 0)
        network_failed = int(self.redis.get("metrics:bookings:network") or 0)
        
        return {
            "total_attempts": total,
            "success_rate": f"{(success / total * 100):.1f}%" if total else "N/A",
            "slot_taken_rate": f"{(slot_taken / total * 100):.1f}%" if total else "N/A",
            "captcha_failure_rate": f"{(captcha_failed / total * 100):.1f}%" if total else "N/A",
            "network_failure_rate": f"{(network_failed / total * 100):.1f}%" if total else "N/A",
        }
    
    def clear_all_metrics(self):
        """Reset all metrics (for testing)"""
        pattern = "metrics:*"
        keys = self.redis.keys(pattern)
        if keys:
            self.redis.delete(*keys)


# Lua script for atomic compare-and-delete (stronger guarantee)
ATOMIC_LOCK_RELEASE_SCRIPT = """
if redis.call('GET', KEYS[1]) == ARGV[1] then
    redis.call('DEL', KEYS[1])
    return 1
else
    return 0
end
"""


class RedisSlotLockManagerStrict(RedisSlotLockManager):
    """Extended version with Lua scripts for stronger guarantees"""
    
    def __init__(self, redis_url: str = "redis://localhost:6379/0"):
        super().__init__(redis_url)
        self.lock_release_script = self.redis.register_script(ATOMIC_LOCK_RELEASE_SCRIPT)
    
    def release_slot_lock_atomic(self, calendar_id: str, monday_str: str, worker_id: str) -> bool:
        """
        Atomically release lock only if we own it (using Lua script).
        Prevents race condition where another worker gets the lock between
        our CHECK and DELETE.
        """
        lock_key = f"lock:slot:{calendar_id}:{monday_str}"
        result = self.lock_release_script(keys=[lock_key], args=[worker_id])
        return result == 1
