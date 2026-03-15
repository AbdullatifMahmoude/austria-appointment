from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from app.database import get_db
from app.bot.monitor import monitor_service
from app import crud, schemas

router = APIRouter(prefix="/monitors", tags=["monitors"])


@router.post("/{reservation_id}/start")
async def start_monitoring(reservation_id: int, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    # Check for pending persons
    next_person = crud.get_next_person_in_queue(db, reservation_id)
    if not next_person:
        raise HTTPException(status_code=400, detail="No pending persons in this reservation")

    # Mark reservation as active
    crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=True))

    success = await monitor_service.start_reservation_monitor(reservation_id)
    if not success:
        raise HTTPException(status_code=400, detail="Already monitoring this reservation")

    return {"message": "Monitoring started", "reservation_id": reservation_id}


@router.post("/{reservation_id}/stop")
async def stop_monitoring(reservation_id: int, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    # Mark reservation as inactive
    crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=False))

    success = await monitor_service.stop_reservation_monitor(reservation_id)
    if not success:
        raise HTTPException(status_code=400, detail="Not monitoring this reservation")

    return {"message": "Monitoring stopped", "reservation_id": reservation_id}


@router.get("/active")
def get_active_monitors():
    return {
        "active_monitors": list(monitor_service.active_tasks.keys())
    }