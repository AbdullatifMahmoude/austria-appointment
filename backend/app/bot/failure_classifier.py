"""
Intelligent booking failure classifier.
Determines whether to retry, abort, or backoff based on error type.
"""

from enum import Enum
from typing import Optional, Dict
import re


class FailureType(Enum):
    """Types of booking failures"""
    SLOT_TAKEN = "slot_taken"              # Unrecoverable - don't retry
    CAPTCHA_REJECTED = "captcha_rejected"  # Recoverable - retry fast
    NETWORK_ERROR = "network"              # Limited retry with backoff
    FORM_VALIDATION = "form_validation"    # Recoverable - different strategy
    SERVER_ERROR = "server_error"          # Limited retry
    UNKNOWN = "unknown"                    # Be cautious - limited retry


class FailureClassification:
    """Result of failure classification"""
    
    def __init__(
        self,
        failure_type: FailureType,
        recoverable: bool,
        max_retries: int,
        backoff_ms: int,
        reason: str
    ):
        self.failure_type = failure_type
        self.recoverable = recoverable
        self.max_retries = max_retries
        self.backoff_ms = backoff_ms
        self.reason = reason
    
    def __repr__(self):
        return (
            f"FailureClassification("
            f"type={self.failure_type.value}, "
            f"recoverable={self.recoverable}, "
            f"max_retries={self.max_retries}, "
            f"reason={self.reason})"
        )


class BookingFailureClassifier:
    """Classify booking failures and decide retry strategy"""
    
    # Patterns to detect in HTML content
    SLOT_TAKEN_PATTERNS = [
        r"allocated otherwise",
        r"no slots? available",
        r"slot is no longer available",
        r"vergeben",  # German
        r"bereits gebucht",  # German
        r"der gewählte termin ist nicht mehr verfügbar",  # German
    ]
    
    NETWORK_ERROR_PATTERNS = [
        r"timeout",
        r"connection refused",
        r"connection reset",
        r"service unavailable",
        r"bad gateway",
        r"gateway timeout",
    ]
    
    SERVER_ERROR_PATTERNS = [
        r"500 internal server error",
        r"error occurred",
        r"something went wrong",
        r"Fehler",  # German
    ]
    
    @staticmethod
    def classify_from_html(html_content: str) -> FailureClassification:
        """
        Classify failure based on HTML response content.
        
        Arguments:
            html_content: Full HTML response from server
        
        Returns:
            FailureClassification with type, retry settings, etc.
        """
        lower_html = html_content.lower()
        
        # Check for SLOT TAKEN (highest priority - stop immediately)
        for pattern in BookingFailureClassifier.SLOT_TAKEN_PATTERNS:
            if re.search(pattern, lower_html, re.IGNORECASE):
                return FailureClassification(
                    failure_type=FailureType.SLOT_TAKEN,
                    recoverable=False,
                    max_retries=0,
                    backoff_ms=0,
                    reason=f"Slot taken (pattern: {pattern})"
                )
        
        # Check for NETWORK ERRORS
        for pattern in BookingFailureClassifier.NETWORK_ERROR_PATTERNS:
            if re.search(pattern, lower_html, re.IGNORECASE):
                return FailureClassification(
                    failure_type=FailureType.NETWORK_ERROR,
                    recoverable=True,
                    max_retries=2,
                    backoff_ms=1000,
                    reason=f"Network error (pattern: {pattern})"
                )
        
        # Check for SERVER ERRORS
        for pattern in BookingFailureClassifier.SERVER_ERROR_PATTERNS:
            if re.search(pattern, lower_html, re.IGNORECASE):
                return FailureClassification(
                    failure_type=FailureType.SERVER_ERROR,
                    recoverable=True,
                    max_retries=1,
                    backoff_ms=2000,
                    reason=f"Server error (pattern: {pattern})"
                )
        
        # Unknown error
        return FailureClassification(
            failure_type=FailureType.UNKNOWN,
            recoverable=True,
            max_retries=3,
            backoff_ms=500,
            reason="Unknown error in HTML response"
        )
    
    @staticmethod
    def classify_from_message(message: str) -> FailureClassification:
        """
        Classify failure based on error message string.
        
        Arguments:
            message: Error message from bot
        
        Returns:
            FailureClassification
        """
        lower_msg = message.lower()
        
        # SLOT TAKEN
        if "slot" in lower_msg and ("taken" in lower_msg or "not available" in lower_msg):
            return FailureClassification(
                failure_type=FailureType.SLOT_TAKEN,
                recoverable=False,
                max_retries=0,
                backoff_ms=0,
                reason=message
            )
        
        # CAPTCHA REJECTED
        if "captcha" in lower_msg and "rejected" in lower_msg:
            return FailureClassification(
                failure_type=FailureType.CAPTCHA_REJECTED,
                recoverable=True,
                max_retries=10,
                backoff_ms=100,  # Fast retry for CAPTCHA
                reason=message
            )
        
        # FORM VALIDATION
        if "validation" in lower_msg or "form" in lower_msg:
            return FailureClassification(
                failure_type=FailureType.FORM_VALIDATION,
                recoverable=True,
                max_retries=1,  # Move to queue instead of retry here
                backoff_ms=0,
                reason=message
            )
        
        # NETWORK
        if any(x in lower_msg for x in ["timeout", "connection", "network"]):
            return FailureClassification(
                failure_type=FailureType.NETWORK_ERROR,
                recoverable=True,
                max_retries=2,
                backoff_ms=1000,
                reason=message
            )
        
        # Unknown
        return FailureClassification(
            failure_type=FailureType.UNKNOWN,
            recoverable=True,
            max_retries=3,
            backoff_ms=500,
            reason=message
        )
    
    @staticmethod
    def classify_page_state(page_object) -> Optional[FailureClassification]:
        """
        Classify failure by examining page state (Playwright page object).
        
        This is faster than parsing full HTML in many cases.
        """
        # This would need actual page object methods
        # Placeholder for now
        return None


# Retry strategy presets
RETRY_STRATEGY_PRESETS = {
    "aggressive": {
        "slot_taken": {"max_retries": 0, "backoff_ms": 0},
        "captcha_rejected": {"max_retries": 8, "backoff_ms": 50},
        "network": {"max_retries": 3, "backoff_ms": 500},
        "server_error": {"max_retries": 2, "backoff_ms": 1000},
    },
    "balanced": {
        "slot_taken": {"max_retries": 0, "backoff_ms": 0},
        "captcha_rejected": {"max_retries": 6, "backoff_ms": 100},
        "network": {"max_retries": 2, "backoff_ms": 1000},
        "server_error": {"max_retries": 1, "backoff_ms": 2000},
    },
    "conservative": {
        "slot_taken": {"max_retries": 0, "backoff_ms": 0},
        "captcha_rejected": {"max_retries": 3, "backoff_ms": 200},
        "network": {"max_retries": 1, "backoff_ms": 2000},
        "server_error": {"max_retries": 0, "backoff_ms": 0},
    },
}


# Example usage:
"""
classifier = BookingFailureClassifier()

# From server HTML response:
classification = classifier.classify_from_html(page_html)
print(f"Recoverable: {classification.recoverable}")
print(f"Max retries: {classification.max_retries}")
print(f"Backoff: {classification.backoff_ms}ms")

# In booking loop:
if not classification.recoverable:
    print("STOP - unrecoverable error")
    return result

for attempt in range(classification.max_retries):
    await asyncio.sleep(classification.backoff_ms / 1000)
    result = await retry_booking()
    if result["success"]:
        return result
"""
