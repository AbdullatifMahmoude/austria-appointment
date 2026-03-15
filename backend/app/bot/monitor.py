from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.date import DateTrigger
from app.database import SessionLocal
from app import crud, schemas
from app.bot.appointment_bot import AppointmentBot
from app.bot.browser_manager import browser_manager
from app.bot.fast_checker import check_calendar_fast
from app.core.config import settings
from app.api.websocket import manager
import asyncio
from datetime import datetime, timedelta
import json
import random
import gc


class MonitorService:
    """
    Manages concurrent appointment monitoring — ONE bot instance per RESERVATION.
    Each reservation worker maintains its own persistent browser context/page
    provided by the BrowserManager.
    """

    def __init__(self):
        self.scheduler = AsyncIOScheduler()
        self.active_jobs = {}       # reservation_id -> job_id
        self.running_locks = {}     # reservation_id -> asyncio.Lock
        self.is_stopping = False

    async def start(self):
        self.scheduler.start()
        print("Monitor service starting...")

        # Initialize the global browser instance
        await browser_manager.start()

        # Reset any stuck 'in_progress' persons to 'pending'
        db = SessionLocal()
        try:
            crud.reset_all_in_progress(db)
            crud.seed_reservations(db, settings.AVAILABLE_CALENDARS)

            # Auto-start active reservations that have pending persons
            active_reservations = crud.get_active_reservations_with_pending(db)
            for reservation in active_reservations:
                await self.start_reservation_monitor(reservation.id)
        finally:
            db.close()

    async def stop(self):
        self.is_stopping = True
        self.scheduler.shutdown(wait=False)
        # Cleanup browser
        await browser_manager.stop()
        print("Monitor service stopped")

    async def start_reservation_monitor(self, reservation_id: int):
        """Start monitoring for a specific reservation."""
        if reservation_id in self.active_jobs:
            return False  # Already monitoring

        self.running_locks[reservation_id] = asyncio.Lock()

        # Schedule first run with a small random stagger
        delay = random.uniform(1, 5)
        job = self.scheduler.add_job(
            self.check_reservation,
            DateTrigger(run_date=datetime.now() + timedelta(seconds=delay)),
            id=f"reservation_{reservation_id}",
            args=[reservation_id],
            replace_existing=True,
            misfire_grace_time=3600,
        )

        self.active_jobs[reservation_id] = job.id

        await manager.broadcast(json.dumps({
            "type": "monitoring_started",
            "reservation_id": reservation_id,
            "timestamp": datetime.now().isoformat(),
        }))

        return True

    async def stop_reservation_monitor(self, reservation_id: int):
        """Stop monitoring for a specific reservation."""
        if reservation_id not in self.active_jobs:
            return False

        job_id = self.active_jobs[reservation_id]
        try:
            self.scheduler.remove_job(job_id)
        except Exception:
            pass
        del self.active_jobs[reservation_id]
        self.running_locks.pop(reservation_id, None)

        # Close the browser context for this reservation
        await browser_manager.close_reservation_context(reservation_id)

        # Reset any in_progress persons back to pending
        db = SessionLocal()
        try:
            persons = crud.get_all_persons_in_reservation(db, reservation_id)
            for p in persons:
                if p.status == "in_progress":
                    crud.reset_person_status(db, p.id)
        finally:
            db.close()

        await manager.broadcast(json.dumps({
            "type": "monitoring_stopped",
            "reservation_id": reservation_id,
            "timestamp": datetime.now().isoformat(),
        }))

        return True

    async def check_reservation(self, reservation_id: int):
        """
        Check appointments for a reservation.
        Reuses browser context and page from BrowserManager.
        """
        lock = self.running_locks.get(reservation_id)
        if lock and lock.locked():
            print(f"Reservation {reservation_id}: previous check still running, skipping")
            return

        db = SessionLocal()
        bot = None

        try:
            async with lock:
                # Get the reservation
                reservation = crud.get_reservation(db, reservation_id)
                if not reservation or not reservation.is_active:
                    await self.stop_reservation_monitor(reservation_id)
                    return

                # Get the first pending person in queue
                person = crud.get_next_person_in_queue(db, reservation_id)
                if not person:
                    print(f"Reservation {reservation_id}: no pending persons, stopping monitor")
                    crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=False))
                    await self.stop_reservation_monitor(reservation_id)
                    return

                calendar_id = reservation.calendar_id
                person_label = f"{person.firstname} {person.lastname}"

                # Mark person as in_progress
                crud.mark_person_in_progress(db, person.id)

                # Broadcast checking status
                await manager.broadcast(json.dumps({
                    "type": "log",
                    "reservation_id": reservation_id,
                    "person_id": person.id,
                    "data": {
                        "calendar_id": calendar_id,
                        "status": "checking",
                        "message": f"Checking reservation {reservation.name} for {person_label}",
                    },
                }))

                # ── Get Persistent Browser Context ──
                try:
                    context = await browser_manager.get_context(reservation_id)
                except Exception as e:
                    print(f"Failed to get browser context for {reservation_id}: {e}")
                    raise

                # ── Step 0: Fast HTTP Check ──
                # Use Playwright's lightweight request context
                is_available = await check_calendar_fast(context, calendar_id)
                
                if not is_available:
                    # No slots found via fast checker
                    print(f"[{calendar_id}] ({person_label}) Fast Check: No slots")
                    # IMPORTANT: Reset person to pending so they aren't lost in the next loop
                    crud.reset_person_status(db, person.id)
                    
                    await manager.broadcast(json.dumps({
                        "type": "no_slots",
                        "reservation_id": reservation_id,
                        "person_id": person.id,
                        "data": {
                            "message": "No slots available at the moment",
                            "person_name": person_label,
                        },
                    }))
                    return

                print(f"[{calendar_id}] SLOT DETECTED! Starting full browser flow for {person_label}...")

                # ── Get/Create Page only when needed ──
                page = await browser_manager.get_page(reservation_id)

                # ── Setup Bot with reused page ──
                bot = AppointmentBot(
                    page=page,
                    context=context,
                    person_label=person_label
                )
                await bot.init()

                # Prepare user data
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

                # ── Run the monitor loop ──
                result = await bot.monitor_person(
                    settings.BASE_URL,
                    [calendar_id],
                    user_data,
                    status_callback,
                )

                # ── Process result ──
                if result.get("success"):
                    appointment = crud.create_appointment(
                        db,
                        person.id,
                        schemas.AppointmentBase(
                            calendar_id=calendar_id,
                            appointment_date=result.get("details", {}).get("date", "Unknown"),
                            appointment_time=result.get("details", {}).get("time", "Unknown"),
                        ),
                        confirmation_code=result.get("details", {}).get("confirmation_code"),
                    )

                    crud.create_log(
                        db,
                        person.id,
                        schemas.MonitorLogBase(
                            calendar_id=calendar_id,
                            status="booked",
                            message=f"Appointment booked! Confirmation: {appointment.confirmation_code or 'N/A'}",
                        ),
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

                    next_person = crud.get_next_person_in_queue(db, reservation_id)
                    if not next_person:
                        print(f"Reservation {reservation_id}: all persons booked, stopping")
                        crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=False))
                        await self.stop_reservation_monitor(reservation_id)

                else:
                    # Reset person back to pending
                    crud.reset_person_status(db, person.id)

                    status = "error" if "Error" in result.get("message", "") else "no_slots"

                    await manager.broadcast(json.dumps({
                        "type": status,
                        "reservation_id": reservation_id,
                        "person_id": person.id,
                        "data": {
                            "message": result.get("message"),
                            "person_name": person_label,
                        },
                    }))

        except Exception as e:
            error_msg = str(e)
            print(f"Error checking reservation {reservation_id}: {error_msg}")

            # ONLY rotate context if the handler is actually closed/dead.
            # Network-level resets (ECONNRESET) should just trigger a delay, not a closure.
            is_fatal = any(x in error_msg.lower() for x in ["closed", "not connected", "broken pipe"])
            if is_fatal:
                print(f"[{reservation_id}] Fatal browser/context error, forcing rotation...")
                await browser_manager.close_reservation_context(reservation_id)
            else:
                print(f"[{reservation_id}] Network issue ({error_msg}), waiting for retry...")

            try:
                from app import models as _models
                persons_in_progress = db.query(_models.Person).filter_by(
                    reservation_id=reservation_id, status="in_progress"
                ).all()
                for p in persons_in_progress:
                    crud.reset_person_status(db, p.id)
            except:
                pass

            await manager.broadcast(json.dumps({
                "type": "error",
                "reservation_id": reservation_id,
                "data": {"message": f"Connection error: {error_msg}"},
            }))

        finally:
            if db:
                db.close()
            gc.collect()

            # ALWAYS schedule NEXT run if still active
            if reservation_id in self.active_jobs and not self.is_stopping:
                # determine delay based on what happened
                # if inside the exception block, we want a longer delay
                # but 'e' might not be defined if no exception occurred.
                
                # Check if we are in an error state by looking at the last log or just using a flag
                is_error = 'e' in locals() and e is not None
                
                if is_error:
                    # After an error, back off significantly
                    delay = random.uniform(8.0, 15.0)
                else:
                    # Normal fast check delay: 1.2 to 2.5 seconds (Safer for server)
                    delay = random.uniform(1.2, 2.5)
                
                next_run = datetime.now() + timedelta(seconds=delay)
                self.scheduler.add_job(
                    self.check_reservation,
                    DateTrigger(run_date=next_run),
                    id=f"reservation_{reservation_id}",
                    args=[reservation_id],
                    replace_existing=True,
                    misfire_grace_time=3600,
                )


# Global monitor service instance
monitor_service = MonitorService()