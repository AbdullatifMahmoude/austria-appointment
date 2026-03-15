from app.database import SessionLocal
from app import crud, schemas
from app.bot.appointment_bot import AppointmentBot
from app.bot.browser_manager import browser_manager
from app.bot.fast_checker import check_calendar_fast
from app.core.config import settings
from app.api.websocket import manager
import asyncio
from datetime import datetime
import json
import random
import gc


class MonitorService:
    """
    Manages concurrent appointment monitoring — ONE fixed worker task per RESERVATION.
    Ensures sequential processing of the reservation queue.
    """

    def __init__(self):
        self.active_tasks = {}      # reservation_id -> asyncio.Task
        self.is_stopping = False

    async def start(self):
        print("Monitor service starting...")
        await browser_manager.start()

        db = SessionLocal()
        try:
            crud.reset_all_in_progress(db)
            crud.seed_reservations(db, settings.AVAILABLE_CALENDARS)
            active_reservations = crud.get_active_reservations_with_pending(db)
            for reservation in active_reservations:
                await self.start_reservation_monitor(reservation.id)
        finally:
            db.close()

    async def stop(self):
        self.is_stopping = True
        for rid in list(self.active_tasks.keys()):
            task = self.active_tasks.pop(rid, None)
            if task:
                task.cancel()
        await browser_manager.stop()
        print("Monitor service stopped")

    async def start_reservation_monitor(self, reservation_id: int):
        """Start a persistent background worker for a reservation."""
        if reservation_id in self.active_tasks:
            prev_task = self.active_tasks[reservation_id]
            if not prev_task.done():
                return False
            else:
                self.active_tasks.pop(reservation_id, None)

        async def worker():
            print(f"[{reservation_id}] Worker loop started")
            await asyncio.sleep(random.uniform(1, 3))
            
            while not self.is_stopping:
                try:
                    should_continue = await self.check_reservation(reservation_id)
                    if not should_continue:
                        break
                    
                    # Delay between checks
                    await asyncio.sleep(random.uniform(3.5, 6.0))
                    
                except asyncio.CancelledError:
                    break
                except Exception as e:
                    print(f"[{reservation_id}] Loop error: {e}")
                    await asyncio.sleep(10)
            
            self.active_tasks.pop(reservation_id, None)
            print(f"[{reservation_id}] Worker loop terminated")

        task = asyncio.create_task(worker(), name=f"res_worker_{reservation_id}")
        self.active_tasks[reservation_id] = task
        return True

    async def stop_reservation_monitor(self, reservation_id: int):
        """Cancel the background task for a specific reservation."""
        task = self.active_tasks.pop(reservation_id, None)
        if task:
            task.cancel()
            try:
                # Wait for task to finish cleanup
                await task
            except asyncio.CancelledError:
                pass
            
            # Clean up browser context for this reservation
            await browser_manager.close_reservation_context(reservation_id)
            return True
        return False

    async def check_reservation(self, reservation_id: int) -> bool:
        """
        Runs a check iteration. 
        Only marks a person 'in_progress' if a slot is actually found.
        """
        db = SessionLocal()
        bot = None

        try:
            reservation = crud.get_reservation(db, reservation_id)
            if not reservation or not reservation.is_active:
                return False

            # Always pick the FIRST person who is NOT completed/failed
            # This ensures we STAY on the leader even if they were briefly 'in_progress' 
            # but then we hit a network hiccup or loop reset.
            person = db.query(crud.models.Person).filter(
                crud.models.Person.reservation_id == reservation_id,
                crud.models.Person.status.in_(["pending", "in_progress"])
            ).order_by(crud.models.Person.queue_position).first()
            
            if not person:
                print(f"[{reservation_id}] Queue exhausted, halting worker.")
                crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=False))
                return False

            calendar_id = reservation.calendar_id
            person_label = f"{person.firstname} {person.lastname}"
            print(f"[{reservation_id}] Target: {person_label} (ID: {person.id}, Status: {person.status}) on Cal: {calendar_id}")

            # --- 1. Quick Probe ---
            try:
                context = await browser_manager.get_context(reservation_id)
                # We do NOT mark 'in_progress' here because we want the NEXT loop 
                # iteration to pick the SAME person if no slots are found.
                is_available = await check_calendar_fast(context, calendar_id)
            except Exception as e:
                print(f"[{reservation_id}] ({person_label}) Probe error: {e}")
                return True # Retry next loop

            if not is_available:
                # No slots. Always ensure person is reset to pending 
                # just in case they were stuck in 'in_progress'.
                crud.reset_person_status(db, person.id)
                
                await manager.broadcast(json.dumps({
                    "type": "no_slots",
                    "reservation_id": reservation_id,
                    "person_id": person.id,
                    "data": {"message": "No slots available", "person_name": person_label},
                }))
                return True

            # --- 2. Slot Detected! Full Process ---
            # NOW we lock the person
            crud.mark_person_in_progress(db, person.id)
            print(f"[{calendar_id}] SLOT DETECTED! Starting full browser flow for {person_label}...")
            
            page = await browser_manager.get_page(reservation_id)
            bot = AppointmentBot(page=page, context=context, person_label=person_label)
            await bot.init()

            user_data = {
                "lastname": person.lastname,
                "firstname": person.firstname,
                "date_of_birth": person.date_of_birth,
                "traveldocument_number": person.traveldocument_number,
                "sex": person.sex,
                "street": person.street,
                "postcode": person.postcode,
                "city": person.city,
                "country": person.country,
                "telephone": person.telephone,
                "email": person.email,
                "lastname_at_birth": person.lastname_at_birth or "",
                "nationality_at_birth": person.nationality_at_birth or "",
                "country_of_birth": person.country_of_birth or "",
                "place_of_birth": person.place_of_birth or "",
                "nationality_for_application": person.nationality_for_application,
                "traveldocument_date_of_issue": person.traveldocument_date_of_issue,
                "traveldocument_valid_until": person.traveldocument_valid_until,
                "traveldocument_issuing_authority": person.traveldocument_issuing_authority,
            }

            async def status_callback(event_type, data):
                await manager.broadcast(json.dumps({
                    "type": event_type,
                    "reservation_id": reservation_id,
                    "person_id": person.id,
                    "data": data,
                }))

            result = await bot.monitor_person(settings.BASE_URL, [calendar_id], user_data, status_callback)

            if result.get("success"):
                appointment = crud.create_appointment(
                    db, person.id,
                    schemas.AppointmentBase(
                        calendar_id=calendar_id,
                        appointment_date=result.get("details", {}).get("date", "Unknown"),
                        appointment_time=result.get("details", {}).get("time", "Unknown"),
                    ),
                    confirmation_code=result.get("details", {}).get("confirmation_code")
                )
                crud.mark_person_completed(db, person.id)
                await manager.broadcast(json.dumps({
                    "type": "appointment_booked",
                    "reservation_id": reservation_id,
                    "person_id": person.id,
                    "data": {
                        "appointment_id": appointment.id,
                        "confirmation_code": appointment.confirmation_code,
                        "calendar_id": calendar_id,
                        "person_name": person_label,
                    },
                }))
            else:
                # Revert to pending
                crud.reset_person_status(db, person.id)
                await manager.broadcast(json.dumps({
                    "type": "error",
                    "reservation_id": reservation_id,
                    "person_id": person.id,
                    "data": {"message": result.get("message"), "person_name": person_label},
                }))

        except Exception as e:
            print(f"Error in check_reservation {reservation_id}: {e}")
            if 'person' in locals() and person:
                # Only reset if we actually marked them in_progress
                db.query(crud.models.Person).filter_by(id=person.id, status="in_progress").update({"status": "pending"})
                db.commit()
            
            error_msg = str(e).lower()
            if any(x in error_msg for x in ["closed", "not connected", "broken pipe"]):
                await browser_manager.close_reservation_context(reservation_id)

        finally:
            db.close()
            gc.collect()

        return True


# Global monitor service instance
monitor_service = MonitorService()