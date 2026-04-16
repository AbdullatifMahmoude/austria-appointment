"""
Smart slot continuation system.
When a slot is taken, adds it to a blacklist and immediately triggers re-detection
of remaining slots instead of retrying the same slot.
"""

import asyncio
import json
from typing import Dict, Set, List, Optional, Tuple
from datetime import datetime, timedelta
from enum import Enum


class SlotStatus(Enum):
    """Status of a slot"""
    AVAILABLE = "available"
    TAKEN = "taken"
    BOOKING_IN_PROGRESS = "booking_in_progress"
    BOOKED = "booked"
    BLACKLISTED = "blacklisted"


class SlotContinuationManager:
    """Manages slot continuation: when slot fails, find next slot instead of retrying."""
    
    def __init__(self, redis_client, calendar_id: str, blacklist_ttl_seconds: int = 30):
        """Initialize slot continuation manager.
        
        Args:
            redis_client: Redis connection
            calendar_id: Calendar ID (e.g., "44281520" for Bachelor)
            blacklist_ttl_seconds: How long to mark slot as blacklisted (default 30s)
        """
        self.redis = redis_client
        self.calendar_id = calendar_id
        self.blacklist_ttl_seconds = blacklist_ttl_seconds
        
        # Local cache for quick checks
        self.blacklist: Set[str] = set()
        self.blacklist_times: Dict[str, float] = {}
    
    async def blacklist_slot(self, slot_id: str, reason: str = "taken") -> None:
        """Add slot to blacklist (prevents retry).
        
        Args:
            slot_id: Slot ID to blacklist
            reason: Reason for blacklist (taken, cancelled, error, etc.)
        """
        key = f"calendar:{self.calendar_id}:blacklist:{slot_id}"
        
        # Set in Redis with TTL
        await self.redis.setex(
            key,
            self.blacklist_ttl_seconds,
            json.dumps({
                "reason": reason,
                "added_at": datetime.now().isoformat(),
                "expires_at": (datetime.now() + timedelta(seconds=self.blacklist_ttl_seconds)).isoformat(),
            })
        )
        
        # Also update local cache
        self.blacklist.add(slot_id)
        self.blacklist_times[slot_id] = datetime.now().timestamp()
    
    async def is_blacklisted(self, slot_id: str) -> bool:
        """Check if slot is blacklisted"""
        key = f"calendar:{self.calendar_id}:blacklist:{slot_id}"
        exists = await self.redis.exists(key)
        return exists > 0
    
    async def get_blacklist_reason(self, slot_id: str) -> Optional[str]:
        """Get blacklist reason for a slot"""
        key = f"calendar:{self.calendar_id}:blacklist:{slot_id}"
        data = await self.redis.get(key)
        
        if data:
            entry = json.loads(data)
            return entry.get("reason")
        
        return None
    
    async def clean_expired_blacklist(self) -> int:
        """Remove expired slots from local blacklist cache.
        
        Returns: Number of expired slots removed
        """
        now = datetime.now().timestamp()
        expired = []
        
        for slot_id, blacklisted_at in self.blacklist_times.items():
            if now - blacklisted_at > self.blacklist_ttl_seconds:
                expired.append(slot_id)
        
        for slot_id in expired:
            self.blacklist.discard(slot_id)
            self.blacklist_times.pop(slot_id, None)
        
        return len(expired)
    
    async def get_blacklist(self) -> List[Tuple[str, str]]:
        """Get all currently blacklisted slots with reasons.
        
        Returns:
            List of (slot_id, reason) tuples
        """
        pattern = f"calendar:{self.calendar_id}:blacklist:*"
        keys = await self.redis.keys(pattern)
        
        results = []
        for key in keys:
            data = await self.redis.get(key)
            if data:
                entry = json.loads(data)
                slot_id = key.split(":")[-1]
                results.append((slot_id, entry.get("reason", "unknown")))
        
        return results


class SlotContinuationTracker:
    """Track slot continuation attempts and statistics"""
    
    def __init__(self, redis_client, calendar_id: str):
        self.redis = redis_client
        self.calendar_id = calendar_id
    
    async def record_attempt(
        self,
        slot_id: str,
        status: SlotStatus,
        attempt_number: int = 1,
        duration_seconds: float = 0.0,
    ) -> None:
        """Record a booking attempt for analytics.
        
        Args:
            slot_id: Slot that was attempted
            status: Result of attempt
            attempt_number: Which attempt this was (1, 2, 3...)
            duration_seconds: How long the attempt took
        """
        key = f"calendar:{self.calendar_id}:attempts:{slot_id}:{datetime.now().isoformat()}"
        
        await self.redis.setex(
            key,
            86400,  # Keep for 24 hours
            json.dumps({
                "status": status.value,
                "attempt_number": attempt_number,
                "duration_seconds": duration_seconds,
                "timestamp": datetime.now().isoformat(),
            })
        )
    
    async def get_slot_history(self, slot_id: str) -> List[Dict]:
        """Get history of attempts for a slot"""
        pattern = f"calendar:{self.calendar_id}:attempts:{slot_id}:*"
        keys = await self.redis.keys(pattern)
        
        results = []
        for key in sorted(keys):
            data = await self.redis.get(key)
            if data:
                results.append(json.loads(data))
        
        return results
    
    async def get_statistics(self) -> Dict:
        """Get overall statistics for this calendar"""
        pattern = f"calendar:{self.calendar_id}:attempts:*"
        keys = await self.redis.keys(pattern)
        
        stats = {
            "total_attempts": len(keys),
            "booked": 0,
            "taken": 0,
            "errors": 0,
            "average_duration_seconds": 0.0,
        }
        
        total_duration = 0.0
        
        for key in keys:
            data = await self.redis.get(key)
            if data:
                entry = json.loads(data)
                status = entry.get("status")
                
                if status == "booked":
                    stats["booked"] += 1
                elif status == "taken":
                    stats["taken"] += 1
                else:
                    stats["errors"] += 1
                
                total_duration += entry.get("duration_seconds", 0)
        
        if stats["total_attempts"] > 0:
            stats["average_duration_seconds"] = total_duration / stats["total_attempts"]
        
        return stats


class MultiQueueSlotManager:
    """Manage slot detection and continuation across multiple calendars (Bachelor/Master)"""
    
    def __init__(self, redis_client):
        self.redis = redis_client
        self.continuations: Dict[str, SlotContinuationManager] = {}
        self.trackers: Dict[str, SlotContinuationTracker] = {}
    
    def get_continuation_manager(self, calendar_id: str) -> SlotContinuationManager:
        """Get or create continuation manager for calendar"""
        if calendar_id not in self.continuations:
            self.continuations[calendar_id] = SlotContinuationManager(
                self.redis, calendar_id
            )
        return self.continuations[calendar_id]
    
    def get_tracker(self, calendar_id: str) -> SlotContinuationTracker:
        """Get or create tracker for calendar"""
        if calendar_id not in self.trackers:
            self.trackers[calendar_id] = SlotContinuationTracker(
                self.redis, calendar_id
            )
        return self.trackers[calendar_id]
    
    async def handle_booking_failure(
        self,
        calendar_id: str,
        slot_id: str,
        failure_type: str,
    ) -> None:
        """Handle booking failure with smart continuation.
        
        Args:
            calendar_id: Calendar ID
            slot_id: Slot that failed
            failure_type: Type of failure (slot_taken, captcha_error, network_error, etc.)
        """
        continuation = self.get_continuation_manager(calendar_id)
        
        if failure_type == "slot_taken":
            # Blacklist this slot
            await continuation.blacklist_slot(slot_id, "taken")
            
            # This will trigger re-detection in the next cycle
            # The detection logic will skip blacklisted slots
        
        elif failure_type in ["network_error", "server_error", "timeout"]:
            # Transient errors: maybe retry, but also check for alternatives
            # Don't blacklist immediately
            pass
        
        elif failure_type == "captcha_rejected":
            # CAPTCHA error: retry same slot (don't blacklist)
            pass
        
        # Record attempt
        tracker = self.get_tracker(calendar_id)
        await tracker.record_attempt(slot_id, SlotStatus.TAKEN)
    
    async def should_continue_with_slot(
        self,
        calendar_id: str,
        slot_id: str,
    ) -> bool:
        """Check if we should attempt this slot or skip it.
        
        Returns:
            True if slot is available and not blacklisted
        """
        continuation = self.get_continuation_manager(calendar_id)
        return not await continuation.is_blacklisted(slot_id)
    
    async def get_available_slots(
        self,
        calendar_id: str,
        detected_slots: List[str],
    ) -> List[str]:
        """Filter detected slots, removing blacklisted ones.
        
        Args:
            calendar_id: Calendar ID
            detected_slots: Slots detected in this cycle
        
        Returns:
            Filtered list of slots to attempt
        """
        continuation = self.get_continuation_manager(calendar_id)
        available = []
        
        for slot_id in detected_slots:
            if not await continuation.is_blacklisted(slot_id):
                available.append(slot_id)
        
        return available


class SlotContinuationCoordinator:
    """Coordinates slot continuation across multiple workers and calendars"""
    
    def __init__(self, redis_client):
        self.redis = redis_client
        self.multi_queue_manager = MultiQueueSlotManager(redis_client)
        self.re_detect_events: Dict[str, asyncio.Event] = {}
    
    def get_re_detect_event(self, calendar_id: str) -> asyncio.Event:
        """Get event to trigger re-detection for a calendar"""
        if calendar_id not in self.re_detect_events:
            self.re_detect_events[calendar_id] = asyncio.Event()
        return self.re_detect_events[calendar_id]
    
    async def trigger_re_detection(self, calendar_id: str) -> None:
        """Trigger immediate re-detection for a calendar.
        
        Called when a slot fails so we can search for next slot immediately
        instead of waiting for next scheduled scan.
        """
        event = self.get_re_detect_event(calendar_id)
        event.set()
        
        # Clear event after 1 second (to allow waking detection thread)
        await asyncio.sleep(0.1)
        event.clear()
    
    async def on_booking_result(
        self,
        calendar_id: str,
        slot_id: str,
        success: bool,
        failure_type: Optional[str] = None,
    ) -> None:
        """Called when booking attempt completes.
        
        Args:
            calendar_id: Calendar ID
            slot_id: Slot being booked
            success: True if booking succeeded
            failure_type: Type of failure if success=False
        """
        if not success and failure_type == "slot_taken":
            # Immediately trigger re-detection
            manager = self.multi_queue_manager
            await manager.handle_booking_failure(calendar_id, slot_id, failure_type)
            await self.trigger_re_detection(calendar_id)


# Module-level singleton
_coordinator: Optional[SlotContinuationCoordinator] = None


def get_coordinator(redis_client) -> SlotContinuationCoordinator:
    """Get or create singleton coordinator"""
    global _coordinator
    if _coordinator is None:
        _coordinator = SlotContinuationCoordinator(redis_client)
    return _coordinator
