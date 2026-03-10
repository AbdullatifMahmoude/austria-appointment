from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.bot.monitor import monitor_service
from app import crud, schemas

router = APIRouter(prefix="/monitors", tags=["monitors"])


@router.post("/{person_id}/start")
async def start_monitoring(person_id: int, db: Session = Depends(get_db)):
    person = crud.get_person(db, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")

    # Mark person as active in DB
    crud.update_person(db, person_id, schemas.PersonUpdate(is_active=True))

    success = await monitor_service.start_monitoring(person_id)
    if not success:
        raise HTTPException(status_code=400, detail="Already monitoring this person")

    return {"message": "Monitoring started", "person_id": person_id}


@router.post("/{person_id}/stop")
async def stop_monitoring(person_id: int, db: Session = Depends(get_db)):
    person = crud.get_person(db, person_id)
    if not person:
        raise HTTPException(status_code=404, detail="Person not found")

    success = await monitor_service.stop_monitoring(person_id)
    if not success:
        raise HTTPException(status_code=400, detail="Not monitoring this person")

    # Mark person as inactive in DB
    crud.update_person(db, person_id, schemas.PersonUpdate(is_active=False))

    return {"message": "Monitoring stopped", "person_id": person_id}


@router.get("/active")
def get_active_monitors():
    return {
        "active_monitors": list(monitor_service.active_jobs.keys())
    }