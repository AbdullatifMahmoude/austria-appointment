"""
Fair multi-track worker system for simultaneous Bachelor + Master booking.
Prevents starvation and ensures both calendars get equal opportunity.
"""

import asyncio
from typing import List, Dict, Optional, Callable, Any
from dataclasses import dataclass
from enum import Enum
import logging
from datetime import datetime
import json


logger = logging.getLogger(__name__)


class WorkerType(Enum):
    """Type of worker"""
    DETECTION = "detection"
    BOOKING = "booking"


@dataclass
class WorkerMetrics:
    """Metrics for a single worker"""
    worker_id: str
    calendar_id: str
    worker_type: WorkerType
    
    attempts: int = 0
    successes: int = 0
    failures: int = 0
    total_duration_seconds: float = 0.0
    start_time: str = None
    last_activity: str = None
    
    def __post_init__(self):
        if self.start_time is None:
            self.start_time = datetime.now().isoformat()
        if self.last_activity is None:
            self.last_activity = self.start_time
    
    def record_attempt(self, success: bool, duration_seconds: float):
        """Record an attempt"""
        self.attempts += 1
        if success:
            self.successes += 1
        else:
            self.failures += 1
        self.total_duration_seconds += duration_seconds
        self.last_activity = datetime.now().isoformat()
    
    def get_success_rate(self) -> float:
        """Get success rate (0.0 to 1.0)"""
        if self.attempts == 0:
            return 0.0
        return self.successes / self.attempts
    
    def get_average_duration(self) -> float:
        """Get average duration per attempt"""
        if self.attempts == 0:
            return 0.0
        return self.total_duration_seconds / self.attempts


class FairScheduler:
    """Fair scheduling between multiple calendar/task queues.
    
    Ensures neither Bachelor nor Master gets starved:
    - Bachelor runs, then Master runs, alternating
    - Or: Bachelor gets 10s window, then Master gets 10s window
    
    Prevents one calendar from monopolizing resources.
    """
    
    def __init__(self, time_window_seconds: int = 10):
        """Initialize fair scheduler.
        
        Args:
            time_window_seconds: Each calendar gets this long before switching (default 10s)
        """
        self.time_window_seconds = time_window_seconds
        self.queues: Dict[str, asyncio.Queue] = {}
        self.current_calendar: Optional[str] = None
        self.switch_time: float = 0.0
        self.lock = asyncio.Lock()
    
    def register_queue(self, calendar_id: str, queue: asyncio.Queue) -> None:
        """Register a new queue for a calendar"""
        self.queues[calendar_id] = queue
    
    async def get_next_item(self) -> tuple[str, Any]:  # (calendar_id, item)
        """Get next item with fair scheduling.
        
        Returns:
            (calendar_id, item) - the calendar and the item to process
        
        Usage:
            calendar_id, slot = await scheduler.get_next_item()
            # Process slot...
            await scheduler.mark_round_complete(calendar_id)
        """
        while True:
            async with self.lock:
                # Determine which calendar to serve
                calendar_to_use = await self._choose_calendar()
            
            # Try to get item from this calendar
            queue = self.queues[calendar_to_use]
            
            try:
                # Non-blocking get with timeout
                item = queue.get_nowait()
                return calendar_to_use, item
            except asyncio.QueueEmpty:
                # This queue is empty, try next
                await self._rotate_calendar()
                continue
    
    async def _choose_calendar(self) -> str:
        """Determine which calendar should run next"""
        import time
        
        # First run
        if self.current_calendar is None:
            self.current_calendar = list(self.queues.keys())[0]
            self.switch_time = time.time()
            return self.current_calendar
        
        # Check if time window expired
        now = time.time()
        if now - self.switch_time > self.time_window_seconds:
            await self._rotate_calendar()
        
        return self.current_calendar
    
    async def _rotate_calendar(self) -> None:
        """Rotate to next calendar"""
        import time
        
        calendar_ids = list(self.queues.keys())
        current_index = calendar_ids.index(self.current_calendar)
        next_index = (current_index + 1) % len(calendar_ids)
        
        self.current_calendar = calendar_ids[next_index]
        self.switch_time = time.time()
    
    async def mark_round_complete(self, calendar_id: str) -> None:
        """Mark that we're done processing this calendar's item"""
        # Used by worker to signal completion for metrics
        pass


class WorkerPool:
    """Pool of workers for a specific task (e.g., detection or booking)"""
    
    def __init__(
        self,
        worker_type: WorkerType,
        max_workers: int = 2,
        redis_client=None,
    ):
        """Initialize worker pool.
        
        Args:
            worker_type: Type of worker (detection or booking)
            max_workers: Maximum concurrent workers
            redis_client: Redis connection for persistence
        """
        self.worker_type = worker_type
        self.max_workers = max_workers
        self.redis = redis_client
        
        self.workers: Dict[str, asyncio.Task] = {}
        self.metrics: Dict[str, WorkerMetrics] = {}
        self.semaphore = asyncio.Semaphore(max_workers)
    
    async def spawn_worker(
        self,
        worker_id: str,
        calendar_id: str,
        task_func: Callable,
        **kwargs
    ) -> asyncio.Task:
        """Spawn a new worker.
        
        Args:
            worker_id: Unique ID for this worker
            calendar_id: Calendar this worker handles (e.g., "44281520")
            task_func: Async function to run
            **kwargs: Additional arguments passed to task_func
        
        Returns:
            asyncio.Task for the worker
        """
        metrics = WorkerMetrics(
            worker_id=worker_id,
            calendar_id=calendar_id,
            worker_type=self.worker_type,
        )
        self.metrics[worker_id] = metrics
        
        # Create task with semaphore to limit concurrency
        task = asyncio.create_task(
            self._run_worker(worker_id, task_func, metrics, **kwargs)
        )
        
        self.workers[worker_id] = task
        return task
    
    async def _run_worker(
        self,
        worker_id: str,
        task_func: Callable,
        metrics: WorkerMetrics,
        **kwargs
    ) -> None:
        """Internal: run a worker with metrics tracking"""
        try:
            async with self.semaphore:
                await task_func(**kwargs)
        except asyncio.CancelledError:
            logger.info(f"Worker {worker_id} cancelled")
        except Exception as e:
            logger.error(f"Worker {worker_id} error: {e}", exc_info=True)
        finally:
            # Record final metrics to Redis
            if self.redis:
                await self._persist_metrics(worker_id, metrics)
    
    async def _persist_metrics(self, worker_id: str, metrics: WorkerMetrics) -> None:
        """Persist worker metrics to Redis"""
        key = f"worker:metrics:{worker_id}"
        data = {
            "worker_id": metrics.worker_id,
            "calendar_id": metrics.calendar_id,
            "worker_type": metrics.worker_type.value,
            "attempts": metrics.attempts,
            "successes": metrics.successes,
            "failures": metrics.failures,
            "success_rate": metrics.get_success_rate(),
            "average_duration_seconds": metrics.get_average_duration(),
            "total_duration_seconds": metrics.total_duration_seconds,
            "start_time": metrics.start_time,
            "last_activity": metrics.last_activity,
        }
        
        await self.redis.setex(key, 86400, json.dumps(data))
    
    async def get_metrics(self, worker_id: str) -> Optional[WorkerMetrics]:
        """Get metrics for a worker"""
        return self.metrics.get(worker_id)
    
    async def get_all_metrics(self) -> Dict[str, WorkerMetrics]:
        """Get metrics for all workers"""
        return self.metrics.copy()
    
    async def cancel_all(self) -> None:
        """Cancel all workers"""
        for task in self.workers.values():
            task.cancel()
        
        # Wait for all to cancel
        try:
            await asyncio.gather(*self.workers.values())
        except asyncio.CancelledError:
            pass
        
        self.workers.clear()


class MultiTrackSystem:
    """Coordinate multi-track worker system with fair scheduling"""
    
    def __init__(self, redis_client=None):
        self.redis = redis_client
        
        # Worker pools
        self.detection_pool = WorkerPool(WorkerType.DETECTION, max_workers=2, redis_client=redis_client)
        self.booking_pool = WorkerPool(WorkerType.BOOKING, max_workers=3, redis_client=redis_client)
        
        # Fair scheduler
        self.fair_scheduler = FairScheduler(time_window_seconds=10)
        
        # Queues per calendar
        self.detection_queues: Dict[str, asyncio.Queue] = {}
        self.booking_queues: Dict[str, asyncio.Queue] = {}
        
        # Running state
        self.is_running = False
    
    def register_calendar(self, calendar_id: str) -> None:
        """Register a new calendar (e.g., "44281520" for Bachelor)"""
        self.detection_queues[calendar_id] = asyncio.Queue()
        self.booking_queues[calendar_id] = asyncio.Queue()
        self.fair_scheduler.register_queue(calendar_id, self.booking_queues[calendar_id])
    
    async def queue_slot_for_detection(self, calendar_id: str, slot_info: Dict) -> None:
        """Queue a slot for detection"""
        if calendar_id not in self.detection_queues:
            self.register_calendar(calendar_id)
        
        await self.detection_queues[calendar_id].put(slot_info)
    
    async def queue_slot_for_booking(self, calendar_id: str, slot_info: Dict) -> None:
        """Queue a slot for booking"""
        if calendar_id not in self.booking_queues:
            self.register_calendar(calendar_id)
        
        await self.booking_queues[calendar_id].put(slot_info)
    
    async def start(self) -> None:
        """Start the multi-track system"""
        self.is_running = True
        logger.info("Multi-track system started")
    
    async def stop(self) -> None:
        """Stop the multi-track system"""
        self.is_running = False
        await self.detection_pool.cancel_all()
        await self.booking_pool.cancel_all()
        logger.info("Multi-track system stopped")
    
    async def get_system_status(self) -> Dict:
        """Get overall system status"""
        detection_metrics = await self.detection_pool.get_all_metrics()
        booking_metrics = await self.booking_pool.get_all_metrics()
        
        total_attempts = 0
        total_successes = 0
        
        for metrics in list(detection_metrics.values()) + list(booking_metrics.values()):
            total_attempts += metrics.attempts
            total_successes += metrics.successes
        
        return {
            "running": self.is_running,
            "detection_workers": len(self.detection_pool.workers),
            "booking_workers": len(self.booking_pool.workers),
            "detection_metrics": {
                k: {
                    "attempts": m.attempts,
                    "successes": m.successes,
                    "success_rate": m.get_success_rate(),
                }
                for k, m in detection_metrics.items()
            },
            "booking_metrics": {
                k: {
                    "attempts": m.attempts,
                    "successes": m.successes,
                    "success_rate": m.get_success_rate(),
                }
                for k, m in booking_metrics.items()
            },
            "total_attempts": total_attempts,
            "total_successes": total_successes,
            "overall_success_rate": total_successes / total_attempts if total_attempts > 0 else 0.0,
        }


# Singleton instance
_system_instance: Optional[MultiTrackSystem] = None


def get_multi_track_system(redis_client=None) -> MultiTrackSystem:
    """Get singleton multi-track system"""
    global _system_instance
    if _system_instance is None:
        _system_instance = MultiTrackSystem(redis_client)
    return _system_instance
