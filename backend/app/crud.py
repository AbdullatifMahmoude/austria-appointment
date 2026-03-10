from sqlalchemy.orm import Session
from app import models, schemas
from typing import List, Optional


# Person CRUD
def create_person(db: Session, person: schemas.PersonCreate):
    db_person = models.Person(**person.model_dump())
    db.add(db_person)
    db.commit()
    db.refresh(db_person)
    return db_person


def get_person(db: Session, person_id: int):
    return db.query(models.Person).filter(models.Person.id == person_id).first()


def get_person_by_email(db: Session, email: str):
    return db.query(models.Person).filter(models.Person.email == email).first()


def get_persons(db: Session, skip: int = 0, limit: int = 100, active_only: bool = False):
    query = db.query(models.Person)
    if active_only:
        query = query.filter(models.Person.is_active == True)
    return query.offset(skip).limit(limit).all()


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
        db.delete(db_person)
        db.commit()
        return True
    return False


# Monitor Log CRUD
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


# Appointment CRUD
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