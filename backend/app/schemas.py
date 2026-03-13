from pydantic import BaseModel, EmailStr, Field
from typing import List, Optional
from datetime import datetime


# ─── Reservation Schemas ────────────────────────────────────

class ReservationBase(BaseModel):
    calendar_id: str
    name: str


class ReservationCreate(ReservationBase):
    pass


class ReservationUpdate(BaseModel):
    name: Optional[str] = None
    is_active: Optional[bool] = None


class ReservationResponse(ReservationBase):
    id: int
    is_active: bool
    created_at: datetime
    person_count: int = 0
    pending_count: int = 0

    class Config:
        from_attributes = True


# ─── Person Schemas ─────────────────────────────────────────

class PersonBase(BaseModel):
    lastname: str
    firstname: str
    date_of_birth: str = Field(..., pattern=r"^\d{2}/\d{2}/\d{4}$")
    sex: str = Field(..., pattern=r"^[12]$")
    street: str
    postcode: str
    city: str
    country: str
    telephone: str
    email: EmailStr
    lastname_at_birth: Optional[str] = None
    nationality_at_birth: Optional[str] = None
    country_of_birth: Optional[str] = None
    place_of_birth: Optional[str] = None
    nationality_for_application: str
    traveldocument_number: str
    traveldocument_date_of_issue: str = Field(..., pattern=r"^\d{2}/\d{2}/\d{4}$")
    traveldocument_valid_until: str = Field(..., pattern=r"^\d{2}/\d{2}/\d{4}$")
    traveldocument_issuing_authority: str
    reservation_id: Optional[int] = None


class PersonCreate(PersonBase):
    pass


class PersonUpdate(BaseModel):
    lastname: Optional[str] = None
    firstname: Optional[str] = None
    date_of_birth: Optional[str] = None
    sex: Optional[str] = None
    street: Optional[str] = None
    postcode: Optional[str] = None
    city: Optional[str] = None
    country: Optional[str] = None
    telephone: Optional[str] = None
    email: Optional[str] = None
    lastname_at_birth: Optional[str] = None
    nationality_at_birth: Optional[str] = None
    country_of_birth: Optional[str] = None
    place_of_birth: Optional[str] = None
    nationality_for_application: Optional[str] = None
    traveldocument_number: Optional[str] = None
    traveldocument_date_of_issue: Optional[str] = None
    traveldocument_valid_until: Optional[str] = None
    traveldocument_issuing_authority: Optional[str] = None
    reservation_id: Optional[int] = None
    queue_position: Optional[int] = None
    status: Optional[str] = None


class PersonResponse(PersonBase):
    id: int
    created_at: datetime
    reservation_id: Optional[int] = None
    queue_position: Optional[int] = 0
    status: str = "pending"

    class Config:
        from_attributes = True


class PersonQueueItem(BaseModel):
    """Lightweight person info for queue display."""
    id: int
    firstname: str
    lastname: str
    email: str
    traveldocument_number: str
    queue_position: Optional[int] = 0
    status: str

    class Config:
        from_attributes = True


# ─── Queue Reorder Schema ──────────────────────────────────

class QueueReorder(BaseModel):
    person_ids: List[int]  # ordered list of person IDs


# ─── Reservation with Queue ────────────────────────────────

class ReservationWithQueue(ReservationResponse):
    persons: List[PersonQueueItem] = []


# ─── Monitor Log Schemas ───────────────────────────────────

class MonitorLogBase(BaseModel):
    calendar_id: str
    status: str
    message: str


class MonitorLogResponse(MonitorLogBase):
    id: int
    timestamp: datetime
    screenshot_path: Optional[str] = None

    class Config:
        from_attributes = True


# ─── Appointment Schemas ───────────────────────────────────

class AppointmentBase(BaseModel):
    calendar_id: str
    appointment_date: str
    appointment_time: str


class AppointmentResponse(AppointmentBase):
    id: int
    booked_at: datetime
    confirmation_code: Optional[str] = None
    status: str

    class Config:
        from_attributes = True


# ─── WebSocket Message Schemas ─────────────────────────────

class WebSocketMessage(BaseModel):
    type: str  # "log", "status", "appointment_found", "appointment_booked", "error"
    reservation_id: Optional[int] = None
    person_id: Optional[int] = None
    data: dict
    timestamp: datetime = Field(default_factory=datetime.utcnow)


# ─── Calendar Info (kept for backward compat) ─────────────

class CalendarInfo(BaseModel):
    id: str
    name: str