from app.database import SessionLocal
from app import models

db = SessionLocal()
try:
    persons = db.query(models.Person).all()
    print("--- ALL PERSONS ---")
    for p in persons:
        print(f"ID: {p.id} | Name: {p.firstname} {p.lastname} | ResID: {p.reservation_id} | Status: {p.status} | Pos: {p.queue_position}")
    
    res = db.query(models.Reservation).all()
    print("\n--- ALL RESERVATIONS ---")
    for r in res:
        print(f"ID: {r.id} | Name: {r.name} | Calendar: {r.calendar_id} | Active: {r.is_active}")
finally:
    db.close()
