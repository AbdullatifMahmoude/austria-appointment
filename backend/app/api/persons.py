from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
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
        
    new_person = crud.create_person(db, person)
    
    # Start monitoring if active
    if new_person.is_active and new_person.selected_calendars:
        await monitor_service.start_monitoring(new_person.id)
        
    return new_person


@router.get("/", response_model=List[schemas.PersonResponse])
def get_persons(skip: int = 0, limit: int = 100, db: Session = Depends(get_db)):
    return crud.get_persons(db, skip=skip, limit=limit)


@router.get("/active", response_model=List[schemas.PersonResponse])
def get_active_persons(db: Session = Depends(get_db)):
    return crud.get_persons(db, active_only=True)


@router.get("/{person_id}", response_model=schemas.PersonResponse)
def get_person(person_id: int, db: Session = Depends(get_db)):
    db_person = crud.get_person(db, person_id)
    if not db_person:
        raise HTTPException(status_code=404, detail="Person not found")
    return db_person


@router.put("/{person_id}", response_model=schemas.PersonResponse)
async def update_person(person_id: int, person_update: schemas.PersonUpdate, db: Session = Depends(get_db)):
    db_person = crud.update_person(db, person_id, person_update)
    if not db_person:
        raise HTTPException(status_code=404, detail="Person not found")
        
    # Handle monitoring status change
    if person_update.is_active is not None:
        if person_update.is_active:
            await monitor_service.start_monitoring(person_id)
        else:
            await monitor_service.stop_monitoring(person_id)
            
    return db_person


@router.delete("/{person_id}")
async def delete_person(person_id: int, db: Session = Depends(get_db)):
    # Stop monitoring first
    await monitor_service.stop_monitoring(person_id)
    
    success = crud.delete_person(db, person_id)
    if not success:
        raise HTTPException(status_code=404, detail="Person not found")
    return {"message": "Person deleted successfully"}


@router.get("/{person_id}/logs", response_model=List[schemas.MonitorLogResponse])
def get_person_logs(person_id: int, limit: int = 50, db: Session = Depends(get_db)):
    return crud.get_person_logs(db, person_id, limit)


@router.get("/{person_id}/appointments", response_model=List[schemas.AppointmentResponse])
def get_person_appointments(person_id: int, db: Session = Depends(get_db)):
    return crud.get_person_appointments(db, person_id)