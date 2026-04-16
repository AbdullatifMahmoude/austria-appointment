"""
Rate limiting, token bucket, and anti-detection utilities.
Ensures the system appears human-like and doesn't trigger bot detection.
"""

import asyncio
import random
import time
from typing import Dict, List
import hashlib
import json


class TokenBucketRateLimiter:
    """Token bucket algorithm for rate limiting.
    
    Allows configurable requests/second with burst capability.
    More sophisticated than simple per-second limits.
    """
    
    def __init__(
        self,
        tokens_per_second: float = 5.0,
        bucket_size: int = 15,
    ):
        """Initialize token bucket.
        
        Args:
            tokens_per_second: Refill rate (e.g., 5 = 5 tokens/sec)
            bucket_size: Maximum tokens in bucket (allows burst)
        """
        self.tokens_per_second = tokens_per_second
        self.bucket_size = bucket_size
        self.tokens = float(bucket_size)
        self.last_refill = time.time()
        self._lock = asyncio.Lock()
    
    async def acquire(self, tokens: int = 1) -> None:
        """Acquire one or more tokens, waiting if necessary.
        
        This is blocking - will sleep until tokens available.
        """
        async with self._lock:
            while self._get_tokens() < tokens:
                # Sleep 100ms then check again
                await asyncio.sleep(0.1)
                self._refill()
            
            self.tokens -= tokens
    
    def _get_tokens(self) -> float:
        """Get current token count (internal, no lock)"""
        self._refill()
        return self.tokens
    
    def _refill(self) -> None:
        """Add tokens based on elapsed time"""
        now = time.time()
        elapsed = now - self.last_refill
        
        new_tokens = elapsed * self.tokens_per_second
        self.tokens = min(self.bucket_size, self.tokens + new_tokens)
        
        self.last_refill = now
    
    def get_tokens(self) -> float:
        """Public method to get current tokens"""
        return self._get_tokens()
    
    def get_tokens_available(self) -> int:
        """Get integer tokens available (for display)"""
        return int(self.get_tokens())


class JitterManager:
    """Manages random delays to appear human-like."""
    
    def __init__(self):
        self.request_delay_range = (0.2, 0.8)  # 200-800ms
        self.action_delay_range = (0.05, 0.15)  # 50-150ms
        self.think_time = None  # Gaussian distribution
    
    def get_request_jitter(self) -> float:
        """Random delay between requests (200-800ms)"""
        return random.uniform(*self.request_delay_range)
    
    def get_action_jitter(self) -> float:
        """Random delay between UI actions (50-150ms)"""
        return random.uniform(*self.action_delay_range)
    
    def get_think_time(self) -> float:
        """Simulate human thinking time (1-4 seconds, normally distributed)"""
        return random.gauss(mu=2.0, sigma=1.0)  # Centered at 2s ±1s
    
    def get_scan_interval(self, base_seconds: int = 10, variation_percent: int = 20) -> float:
        """Randomize scan interval to avoid detection.
        
        Args:
            base_seconds: Center interval (e.g., 10 seconds)
            variation_percent: Variation range (e.g., ±20%)
        
        Returns:
            Random interval in range [base - variation, base + variation]
        """
        variation = base_seconds * (variation_percent / 100.0)
        return random.uniform(base_seconds - variation, base_seconds + variation)
    
    def apply_time_of_day_adjustment(self, base_interval: int) -> float:
        """Adjust interval based on time of day.
        
        During business hours (9AM-6PM): Slower scanning
        During off-hours: Faster scanning
        
        This simulates humans checking less during work hours.
        """
        import datetime
        
        hour = datetime.datetime.now().hour
        
        if 9 <= hour < 18:
            # Business hours: be more conservative
            return base_interval * random.uniform(1.2, 1.5)
        elif 22 <= hour or hour < 6:
            # Late night/early morning: faster (fewer humans)
            return base_interval * random.uniform(0.6, 0.9)
        else:
            # Evening: normal
            return base_interval * random.uniform(0.9, 1.1)


class HeaderRotator:
    """Rotate HTTP headers to avoid fingerprinting."""
    
    USER_AGENTS = [
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/119.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36",
        "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.1 Safari/605.1.15",
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64; rv:121.0) Gecko/20100101 Firefox/121.0",
    ]
    
    def __init__(self):
        self.current_user_agent_index = random.randint(0, len(self.USER_AGENTS) - 1)
        self.requests_count = 0
        self.rotation_frequency = random.randint(10, 20)  # Rotate every 10-20 requests
    
    def get_user_agent(self) -> str:
        """Get current user agent"""
        self.requests_count += 1
        
        # Rotate periodically
        if self.requests_count % self.rotation_frequency == 0:
            self.current_user_agent_index = random.randint(0, len(self.USER_AGENTS) - 1)
            self.rotation_frequency = random.randint(10, 20)  # New rotation frequency
        
        return self.USER_AGENTS[self.current_user_agent_index]
    
    def get_headers(self) -> Dict[str, str]:
        """Get complete headers dict"""
        return {
            "User-Agent": self.get_user_agent(),
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
            "Accept-Encoding": "gzip, deflate, br",
            "DNT": "1" if random.random() > 0.5 else "",  # 50% have DNT
            "Connection": "keep-alive",
            "Upgrade-Insecure-Requests": "1",
        }


class RetryStrategy:
    """Determine retry strategy based on failure type."""
    
    # Configurable thresholds
    RETRY_CONFIG = {
        "captcha_rejected": {
            "max_retries": 3,
            "backoff_base_ms": 100,
            "multiplier": 1.5,
        },
        "network_error": {
            "max_retries": 2,
            "backoff_base_ms": 500,
            "multiplier": 2.0,
        },
        "server_error": {
            "max_retries": 1,
            "backoff_base_ms": 2000,
            "multiplier": 1.0,
        },
        "slot_taken": {
            "max_retries": 0,  # Don't retry
            "backoff_base_ms": 0,
            "multiplier": 1.0,
        },
    }
    
    @staticmethod
    def get_strategy(failure_type: str) -> Dict:
        """Get retry strategy for failure type"""
        return RetryStrategy.RETRY_CONFIG.get(
            failure_type,
            {
                "max_retries": 1,
                "backoff_base_ms": 500,
                "multiplier": 1.5,
            }
        )
    
    @staticmethod
    async def apply_backoff(attempt: int, failure_type: str) -> None:
        """Apply exponential backoff before retry"""
        config = RetryStrategy.get_strategy(failure_type)
        
        if attempt > config["max_retries"]:
            return  # No backoff needed
        
        base_ms = config["backoff_base_ms"]
        multiplier = config["multiplier"]
        
        # Exponential: base * 1.5^attempt
        backoff_ms = base_ms * (multiplier ** (attempt - 1))
        
        # Add jitter (±20%)
        jitter = backoff_ms * 0.2
        total_ms = backoff_ms + random.uniform(-jitter, jitter)
        
        await asyncio.sleep(total_ms / 1000.0)


class BehaviorRotator:
    """Rotate behaviors to avoid pattern detection"""
    
    def __init__(self):
        self.behavior_profile = random.choice(["conservative", "balanced", "aggressive"])
        self.profile_start_time = time.time()
        self.profile_rotation_interval = 3600  # Change profile every hour
    
    def get_behavior_profile(self) -> str:
        """Get current behavior profile"""
        elapsed = time.time() - self.profile_start_time
        
        if elapsed > self.profile_rotation_interval:
            # Rotate to new profile
            current = self.behavior_profile
            profiles = ["conservative", "balanced", "aggressive"]
            profiles.remove(current)
            
            self.behavior_profile = random.choice(profiles)
            self.profile_start_time = time.time()
        
        return self.behavior_profile
    
    def apply_profile_behavior(self) -> Dict:
        """Get configuration for current profile"""
        profile = self.get_behavior_profile()
        
        profiles = {
            "conservative": {
                "max_concurrent_actions": 1,
                "requests_per_second": 3.5,
                "scan_interval_base": 15,
                "jitter_range": (0.3, 0.8),
            },
            "balanced": {
                "max_concurrent_actions": 2,
                "requests_per_second": 5.0,
                "scan_interval_base": 10,
                "jitter_range": (0.2, 0.6),
            },
            "aggressive": {
                "max_concurrent_actions": 3,
                "requests_per_second": 7.0,
                "scan_interval_base": 8,
                "jitter_range": (0.1, 0.4),
            },
        }
        
        return profiles[profile]


class DetectionRiskMonitor:
    """Monitor system for signs of detection/blocking"""
    
    def __init__(self):
        self.metrics = {
            "rate_limit_hits": 0,
            "connection_errors": 0,
            "timeout_errors": 0,
            "403_errors": 0,
            "429_errors": 0,
        }
        self.last_reset = time.time()
        self.risk_score = 0.0
    
    def record_event(self, event_type: str) -> None:
        """Record a system event"""
        if event_type in self.metrics:
            self.metrics[event_type] += 1
    
    def get_risk_score(self) -> float:
        """Calculate detection risk (0.0 to 1.0)
        
        Returns:
            Risk score: 0.0 = safe, 0.5 = moderate, 1.0 = likely detected
        """
        score = 0.0
        
        # Rate limit hits (most dangerous)
        score += min(self.metrics["rate_limit_hits"] * 0.3, 0.3)
        
        # 429 errors (Too Many Requests)
        score += min(self.metrics["429_errors"] * 0.25, 0.25)
        
        # 403 errors (Forbidden)
        score += min(self.metrics["403_errors"] * 0.2, 0.2)
        
        # Connection errors (suspicious)
        score += min(self.metrics["connection_errors"] * 0.1, 0.1)
        
        # Timeout errors (less suspicious)
        score += min(self.metrics["timeout_errors"] * 0.05, 0.05)
        
        self.risk_score = min(score, 1.0)
        return self.risk_score
    
    def is_likely_detected(self) -> bool:
        """Check if system is likely detected as bot"""
        return self.get_risk_score() >= 0.7
    
    def should_back_off(self) -> bool:
        """Check if system should back off (high risk)"""
        return self.get_risk_score() >= 0.5
    
    def reset_hourly(self) -> None:
        """Reset metrics hourly"""
        now = time.time()
        if now - self.last_reset > 3600:
            self.metrics = {k: 0 for k in self.metrics}
            self.last_reset = now


# Convenience functions
_rate_limiter = None
_jitter_manager = None
_header_rotator = None
_behavior_rotator = None
_risk_monitor = None


def get_rate_limiter(tokens_per_second: float = 5.0) -> TokenBucketRateLimiter:
    """Get singleton rate limiter"""
    global _rate_limiter
    if _rate_limiter is None:
        _rate_limiter = TokenBucketRateLimiter(tokens_per_second)
    return _rate_limiter


def get_jitter_manager() -> JitterManager:
    """Get singleton jitter manager"""
    global _jitter_manager
    if _jitter_manager is None:
        _jitter_manager = JitterManager()
    return _jitter_manager


def get_header_rotator() -> HeaderRotator:
    """Get singleton header rotator"""
    global _header_rotator
    if _header_rotator is None:
        _header_rotator = HeaderRotator()
    return _header_rotator


def get_behavior_rotator() -> BehaviorRotator:
    """Get singleton behavior rotator"""
    global _behavior_rotator
    if _behavior_rotator is None:
        _behavior_rotator = BehaviorRotator()
    return _behavior_rotator


def get_risk_monitor() -> DetectionRiskMonitor:
    """Get singleton risk monitor"""
    global _risk_monitor
    if _risk_monitor is None:
        _risk_monitor = DetectionRiskMonitor()
    return _risk_monitor
