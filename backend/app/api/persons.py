from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List, Optional
from app import crud, models, schemas
from app.database import get_db
from app.bot.monitor import monitor_service

router = APIRouter(prefix="/persons", tags=["persons"])


@router.post("/", response_model=schemas.PersonResponse)
async def create_person(person: schemas.PersonCreate, db: Session = Depends(get_db)):
    # Check if email exists
    db_person = crud.get_person_by_email(db, email=person.email)
    if db_person:
        raise HTTPException(status_code=400, detail="Email already registered")

    # Check if passport exists
    db_person = db.query(models.Person).filter(
        models.Person.traveldocument_number == person.traveldocument_number
    ).first()
    if db_person:
        raise HTTPException(status_code=400, detail="Passport number already registered")

    # Validate reservation exists if provided
    if person.reservation_id:
        reservation = crud.get_reservation(db, person.reservation_id)
        if not reservation:
            raise HTTPException(status_code=400, detail="Reservation not found")

    new_person = crud.create_person(db, person)
    if new_person.reservation_id:
        monitor_service.trigger_refresh(new_person.reservation_id)
    return new_person


@router.get("/active", response_model=List[schemas.PersonResponse])
def get_active_persons(db: Session = Depends(get_db)):
    return db.query(models.Person).filter(models.Person.status == "in_progress").all()


@router.get("/", response_model=List[schemas.PersonResponse])
def get_persons(
    skip: int = 0,
    limit: int = 100,
    reservation_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    return crud.get_persons(db, skip=skip, limit=limit, reservation_id=reservation_id)


@router.get("/{person_id}", response_model=schemas.PersonResponse)
def get_person(person_id: int, db: Session = Depends(get_db)):
    db_person = crud.get_person(db, person_id)
    if not db_person:
        raise HTTPException(status_code=404, detail="Person not found")
    return db_person


@router.put("/{person_id}", response_model=schemas.PersonResponse)
async def update_person(person_id: int, person_update: schemas.PersonUpdate, db: Session = Depends(get_db)):
    # Validate reservation if being changed
    if person_update.reservation_id is not None:
        reservation = crud.get_reservation(db, person_update.reservation_id)
        if not reservation:
            raise HTTPException(status_code=400, detail="Reservation not found")

    db_person = crud.update_person(db, person_id, person_update)
    if not db_person:
        raise HTTPException(status_code=404, detail="Person not found")

    if db_person.reservation_id:
        monitor_service.trigger_refresh(db_person.reservation_id)
        
    return db_person


@router.delete("/{person_id}")
async def delete_person(person_id: int, db: Session = Depends(get_db)):
    db_person = crud.get_person(db, person_id)
    rid = db_person.reservation_id if db_person else None
    
    success = crud.delete_person(db, person_id)
    if not success:
        raise HTTPException(status_code=404, detail="Person not found")
        
    if rid:
        monitor_service.trigger_refresh(rid)
        
    return {"message": "Person deleted successfully"}


@router.get("/{person_id}/logs", response_model=List[schemas.MonitorLogResponse])
def get_person_logs(person_id: int, limit: int = 50, db: Session = Depends(get_db)):
    return crud.get_person_logs(db, person_id, limit)


@router.get("/{person_id}/appointments", response_model=List[schemas.AppointmentResponse])
def get_person_appointments(person_id: int, db: Session = Depends(get_db)):
    return crud.get_person_appointments(db, person_id)


@router.post("/{person_id}/reset-status")
def reset_person_status(person_id: int, db: Session = Depends(get_db)):
    """Reset a person's status back to pending (e.g., after a failed booking)."""
    db_person = crud.get_person(db, person_id)
    if not db_person:
        raise HTTPException(status_code=404, detail="Person not found")
    crud.reset_person_status(db, person_id)
    if db_person.reservation_id:
        monitor_service.trigger_refresh(db_person.reservation_id)
    return {"message": "Status reset to pending"}