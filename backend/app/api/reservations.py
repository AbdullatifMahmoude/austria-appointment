from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session
from typing import List
from app import crud, schemas
from app.database import get_db
from app.bot.monitor import monitor_service

router = APIRouter(prefix="/reservations", tags=["reservations"])


@router.get("/")
def get_reservations(db: Session = Depends(get_db)):
    return crud.get_reservations(db)


@router.post("/", response_model=schemas.ReservationResponse)
def create_reservation(reservation: schemas.ReservationCreate, db: Session = Depends(get_db)):
    existing = crud.get_reservation_by_calendar(db, reservation.calendar_id)
    if existing:
        raise HTTPException(status_code=400, detail="Calendar ID already exists as a reservation")
    return crud.create_reservation(db, reservation)


@router.get("/{reservation_id}")
def get_reservation(reservation_id: int, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    persons = crud.get_all_persons_in_reservation(db, reservation_id)
    person_count = len(persons)
    pending_count = sum(1 for p in persons if p.status == "pending")

    return {
        "id": reservation.id,
        "calendar_id": reservation.calendar_id,
        "name": reservation.name,
        "is_active": reservation.is_active,
        "created_at": reservation.created_at,
        "person_count": person_count,
        "pending_count": pending_count,
        "persons": [
            {
                "id": p.id,
                "firstname": p.firstname,
                "lastname": p.lastname,
                "email": p.email,
                "traveldocument_number": p.traveldocument_number,
                "queue_position": p.queue_position,
                "status": p.status,
            }
            for p in persons
        ],
    }


@router.put("/{reservation_id}")
def update_reservation(reservation_id: int, update: schemas.ReservationUpdate, db: Session = Depends(get_db)):
    reservation = crud.update_reservation(db, reservation_id, update)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")
    
    monitor_service.trigger_refresh(reservation_id)
    return {"message": "Reservation updated", "id": reservation.id}


@router.delete("/{reservation_id}")
async def delete_reservation(reservation_id: int, db: Session = Depends(get_db)):
    # Stop monitor first
    await monitor_service.stop_reservation_monitor(reservation_id)
    success = crud.delete_reservation(db, reservation_id)
    if not success:
        raise HTTPException(status_code=404, detail="Reservation not found")
    return {"message": "Reservation deleted"}


# ─── Queue Management ──────────────────────────────────────

@router.get("/{reservation_id}/queue")
def get_queue(reservation_id: int, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    persons = crud.get_all_persons_in_reservation(db, reservation_id)
    return [
        {
            "id": p.id,
            "firstname": p.firstname,
            "lastname": p.lastname,
            "email": p.email,
            "traveldocument_number": p.traveldocument_number,
            "queue_position": p.queue_position,
            "status": p.status,
        }
        for p in persons
    ]


@router.put("/{reservation_id}/reorder")
def reorder_queue(reservation_id: int, reorder: schemas.QueueReorder, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    crud.reorder_queue(db, reservation_id, reorder.person_ids)
    monitor_service.trigger_refresh(reservation_id)
    return {"message": "Queue reordered"}


# ─── Bot Controls ──────────────────────────────────────────

@router.post("/{reservation_id}/start")
async def start_reservation_bot(reservation_id: int, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    # Check if there are pending persons
    next_person = crud.get_next_person_in_queue(db, reservation_id)
    if not next_person:
        raise HTTPException(status_code=400, detail="No pending persons in this reservation")

    # Mark reservation as active
    crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=True))

    success = await monitor_service.start_reservation_monitor(reservation_id)
    if not success:
        raise HTTPException(status_code=400, detail="Already monitoring this reservation")

    return {"message": "Bot started", "reservation_id": reservation_id}


@router.post("/{reservation_id}/stop")
async def stop_reservation_bot(reservation_id: int, db: Session = Depends(get_db)):
    reservation = crud.get_reservation(db, reservation_id)
    if not reservation:
        raise HTTPException(status_code=404, detail="Reservation not found")

    # Mark reservation as inactive
    crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=False))

    success = await monitor_service.stop_reservation_monitor(reservation_id)
    if not success:
        raise HTTPException(status_code=400, detail="Not monitoring this reservation")

    return {"message": "Bot stopped", "reservation_id": reservation_id}
