from sqlalchemy.orm import Session
from sqlalchemy import func
from app import models, schemas
from typing import List, Optional


# ─── Reservation CRUD ──────────────────────────────────────

def create_reservation(db: Session, reservation: schemas.ReservationCreate):
    db_reservation = models.Reservation(**reservation.model_dump())
    db.add(db_reservation)
    db.commit()
    db.refresh(db_reservation)
    return db_reservation


def get_reservation(db: Session, reservation_id: int):
    return db.query(models.Reservation).filter(models.Reservation.id == reservation_id).first()


def get_reservation_by_calendar(db: Session, calendar_id: str):
    return db.query(models.Reservation).filter(models.Reservation.calendar_id == calendar_id).first()


def get_reservations(db: Session):
    """Get all reservations with person counts using a unified query to avoid N+1."""
    from sqlalchemy import func, case
    
    # Combined subquery for both total and pending counts
    counts_stmt = db.query(
        models.Person.reservation_id,
        func.count(models.Person.id).label('total'),
        # Using dictionary for better compatibility with some SQLA versions
        func.sum(case({models.Person.status == 'pending': 1}, else_=0)).label('pending')
    ).group_by(models.Person.reservation_id).subquery()

    results = db.query(
        models.Reservation,
        func.coalesce(counts_stmt.c.total, 0),
        func.coalesce(counts_stmt.c.pending, 0)
    ).outerjoin(
        counts_stmt, models.Reservation.id == counts_stmt.c.reservation_id
    ).all()

    return [
        {
            "id": r.id,
            "calendar_id": r.calendar_id,
            "name": r.name,
            "is_active": r.is_active,
            "created_at": r.created_at,
            "person_count": int(total),
            "pending_count": int(pending),
        }
        for r, total, pending in results
    ]


def update_reservation(db: Session, reservation_id: int, update: schemas.ReservationUpdate):
    db_reservation = get_reservation(db, reservation_id)
    if not db_reservation:
        return None
    update_data = update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_reservation, field, value)
    db.commit()
    db.refresh(db_reservation)
    return db_reservation


def delete_reservation(db: Session, reservation_id: int):
    db_reservation = get_reservation(db, reservation_id)
    if db_reservation:
        db.delete(db_reservation)
        db.commit()
        return True
    return False


# ─── Person CRUD ───────────────────────────────────────────

def create_person(db: Session, person: schemas.PersonCreate):
    person_data = person.model_dump()

    # Auto-assign queue_position to end of reservation queue
    reservation_id = person_data.get("reservation_id")
    if reservation_id:
        max_pos = db.query(func.max(models.Person.queue_position)).filter(
            models.Person.reservation_id == reservation_id
        ).scalar() or 0
        person_data["queue_position"] = max_pos + 1
    else:
        person_data["queue_position"] = 0

    person_data["status"] = "pending"

    db_person = models.Person(**person_data)
    db.add(db_person)
    db.commit()
    db.refresh(db_person)
    return db_person


def get_person(db: Session, person_id: int):
    return db.query(models.Person).filter(models.Person.id == person_id).first()


def get_person_by_email(db: Session, email: str):
    return db.query(models.Person).filter(models.Person.email == email).first()


def get_persons(db: Session, skip: int = 0, limit: int = 100, reservation_id: Optional[int] = None):
    query = db.query(models.Person)
    if reservation_id is not None:
        query = query.filter(models.Person.reservation_id == reservation_id)
    return query.order_by(models.Person.queue_position).offset(skip).limit(limit).all()


def update_person(db: Session, person_id: int, person_update: schemas.PersonUpdate):
    db_person = get_person(db, person_id)
    if not db_person:
        return None

    update_data = person_update.model_dump(exclude_unset=True)
    for field, value in update_data.items():
        setattr(db_person, field, value)

    db.commit()
    db.refresh(db_person)
    return db_person


def delete_person(db: Session, person_id: int):
    db_person = get_person(db, person_id)
    if db_person:
        reservation_id = db_person.reservation_id
        db.delete(db_person)
        db.commit()
        # Re-compact queue positions after deletion
        if reservation_id:
            _recompact_queue(db, reservation_id)
        return True
    return False


# ─── Queue Management ─────────────────────────────────────

def get_persons_in_queue(db: Session, reservation_id: int):
    """Get persons in a reservation ordered by queue_position, only pending ones."""
    return db.query(models.Person).filter(
        models.Person.reservation_id == reservation_id,
        models.Person.status == "pending"
    ).order_by(models.Person.queue_position).all()


def get_all_persons_in_reservation(db: Session, reservation_id: int):
    """Get ALL persons in a reservation ordered by queue_position (any status)."""
    return db.query(models.Person).filter(
        models.Person.reservation_id == reservation_id
    ).order_by(models.Person.queue_position).all()


def get_next_person_in_queue(db: Session, reservation_id: int):
    """Get the first pending person in the queue for a reservation."""
    return db.query(models.Person).filter(
        models.Person.reservation_id == reservation_id,
        models.Person.status == "pending"
    ).order_by(models.Person.queue_position).first()


def reorder_queue(db: Session, reservation_id: int, person_ids: List[int]):
    """Reorder persons in a reservation queue based on the given order of IDs."""
    for position, person_id in enumerate(person_ids, start=1):
        db.query(models.Person).filter(
            models.Person.id == person_id,
            models.Person.reservation_id == reservation_id
        ).update({"queue_position": position})
    db.commit()


def mark_person_completed(db: Session, person_id: int):
    """Mark a person as completed after successful booking."""
    db_person = get_person(db, person_id)
    if db_person:
        db_person.status = "completed"
        db.commit()
        db.refresh(db_person)
    return db_person


def mark_person_failed(db: Session, person_id: int):
    """Mark a person as failed (will be skipped, can be reset to pending)."""
    db_person = get_person(db, person_id)
    if db_person:
        db_person.status = "failed"
        db.commit()
        db.refresh(db_person)
    return db_person


def mark_person_in_progress(db: Session, person_id: int):
    """Mark a person as currently being processed by the bot."""
    db_person = get_person(db, person_id)
    if db_person:
        db_person.status = "in_progress"
        db.commit()
        db.refresh(db_person)
    return db_person


def reset_person_status(db: Session, person_id: int):
    """Reset a person's status back to pending, only if it's not already pending."""
    db.query(models.Person).filter(
        models.Person.id == person_id,
        models.Person.status != "pending"
    ).update({"status": "pending"})
    db.commit()
    return get_person(db, person_id)


def move_person_to_bottom(db: Session, person_id: int):
    """Move a person to the bottom of the queue and reset status to pending."""
    db_person = get_person(db, person_id)
    if db_person:
        max_pos = db.query(func.max(models.Person.queue_position)).filter(
            models.Person.reservation_id == db_person.reservation_id
        ).scalar() or 0
        db_person.queue_position = max_pos + 1
        db_person.status = "pending"
        db.commit()
        db.refresh(db_person)
    return db_person


def reset_all_in_progress(db: Session):
    """Reset all in_progress persons to pending (typically on startup)."""
    db.query(models.Person).filter(models.Person.status == "in_progress").update({"status": "pending"})
    db.commit()


def _recompact_queue(db: Session, reservation_id: int):
    """Re-number queue positions after a deletion to keep them sequential."""
    persons = db.query(models.Person).filter(
        models.Person.reservation_id == reservation_id
    ).order_by(models.Person.queue_position).all()
    for i, person in enumerate(persons, start=1):
        person.queue_position = i
    db.commit()


# ─── Reservations with pending persons ─────────────────────

def get_active_reservations_with_pending(db: Session):
    """Get reservations that are active AND have at least one pending person efficiently."""
    return db.query(models.Reservation)\
        .join(models.Person)\
        .filter(models.Reservation.is_active == True)\
        .filter(models.Person.status == "pending")\
        .distinct().all()


# ─── Monitor Log CRUD ──────────────────────────────────────

def create_log(db: Session, person_id: int, log: schemas.MonitorLogBase, screenshot_path: Optional[str] = None):
    db_log = models.MonitorLog(
        person_id=person_id,
        calendar_id=log.calendar_id,
        status=log.status,
        message=log.message,
        screenshot_path=screenshot_path
    )
    db.add(db_log)
    db.commit()
    db.refresh(db_log)
    return db_log


def get_person_logs(db: Session, person_id: int, limit: int = 50):
    return db.query(models.MonitorLog)\
        .filter(models.MonitorLog.person_id == person_id)\
        .order_by(models.MonitorLog.timestamp.desc())\
        .limit(limit).all()


# ─── Appointment CRUD ──────────────────────────────────────

def create_appointment(db: Session, person_id: int, appointment: schemas.AppointmentBase, confirmation_code: Optional[str] = None):
    db_appointment = models.Appointment(
        person_id=person_id,
        calendar_id=appointment.calendar_id,
        appointment_date=appointment.appointment_date,
        appointment_time=appointment.appointment_time,
        confirmation_code=confirmation_code
    )
    db.add(db_appointment)
    db.commit()
    db.refresh(db_appointment)
    return db_appointment


def get_person_appointments(db: Session, person_id: int):
    return db.query(models.Appointment)\
        .filter(models.Appointment.person_id == person_id)\
        .order_by(models.Appointment.booked_at.desc()).all()


# ─── Seed Reservations ─────────────────────────────────────

def seed_reservations(db: Session, calendars: dict):
    """Seed reservation records from config if they don't exist, and update names if they changed."""
    for calendar_id, name in calendars.items():
        existing = get_reservation_by_calendar(db, calendar_id)
        if not existing:
            db.add(models.Reservation(calendar_id=calendar_id, name=name))
        else:
            if existing.name != name:
                existing.name = name
    db.commit()