from apscheduler.schedulers.asyncio import AsyncIOScheduler
from app.database import SessionLocal
from app import crud, schemas
from app.bot.appointment_bot import AppointmentBot
from app.core.config import settings
from app.api.websocket import manager
import asyncio
from datetime import datetime, timedelta
import json
import random
from apscheduler.triggers.date import DateTrigger


class MonitorService:
    """
    Manages concurrent appointment monitoring for multiple people.
    Each person gets their OWN browser instance (via AppointmentBot)
    so they all run independently and simultaneously.
    """

    def __init__(self):
        self.scheduler = AsyncIOScheduler()
        self.active_jobs = {}       # person_id -> job_id
        self.running_locks = {}     # person_id -> asyncio.Lock (prevent overlapping checks)
        self.playwright = None
        self.browser = None
        self.is_stopping = False

    async def start(self):
        self.scheduler.start()
        print("Monitor service started")

        # Start shared playwright and browser instance
        from playwright.async_api import async_playwright
        self.playwright = await async_playwright().start()
        self.browser = await self.playwright.chromium.launch(
            headless=settings.HEADLESS,
            args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
        )

        # Load active persons from DB and start monitoring
        db = SessionLocal()
        try:
            active_persons = crud.get_persons(db, active_only=True)
            for person in active_persons:
                await self.start_monitoring(person.id)
        finally:
            db.close()

    async def stop(self):
        self.is_stopping = True
        self.scheduler.shutdown(wait=False)
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()

    async def start_monitoring(self, person_id: int):
        """Start monitoring for a specific person."""
        if person_id in self.active_jobs:
            return False  # Already monitoring

        # Create a lock so overlapping scheduler ticks don't
        # launch two browsers for the same person
        self.running_locks[person_id] = asyncio.Lock()

        # Schedule first run with a small random stagger to avoid concurrent site hits
        delay = random.uniform(1, 5)
        job = self.scheduler.add_job(
            self.check_person_appointments,
            DateTrigger(run_date=datetime.now() + timedelta(seconds=delay)),
            id=f"person_{person_id}",
            args=[person_id],
            replace_existing=True,
            misfire_grace_time=3600,
        )

        self.active_jobs[person_id] = job.id

        await manager.broadcast(json.dumps({
            "type": "monitoring_started",
            "person_id": person_id,
            "timestamp": datetime.now().isoformat(),
        }))

        return True

    async def stop_monitoring(self, person_id: int):
        """Stop monitoring for a specific person."""
        if person_id not in self.active_jobs:
            return False

        job_id = self.active_jobs[person_id]
        try:
            self.scheduler.remove_job(job_id)
        except Exception:
            pass
        del self.active_jobs[person_id]

        # Clean up lock
        self.running_locks.pop(person_id, None)

        await manager.broadcast(json.dumps({
            "type": "monitoring_stopped",
            "person_id": person_id,
            "timestamp": datetime.now().isoformat(),
        }))

        return True

    async def check_person_appointments(self, person_id: int):
        """
        Check appointments for a specific person.
        Each invocation creates its OWN browser — multiple people
        run concurrently with separate browser instances.
        """
        # Prevent overlapping runs for the SAME person
        lock = self.running_locks.get(person_id)
        if lock and lock.locked():
            print(f"Person {person_id}: previous check still running, skipping")
            return

        db = SessionLocal()
        bot = None

        try:
            async with lock:
                person = crud.get_person(db, person_id)
                if not person or not person.is_active:
                    await self.stop_monitoring(person_id)
                    return

                calendar_ids = person.selected_calendars or list(
                    settings.AVAILABLE_CALENDARS.keys()
                )

                # Log that we're starting a check via WebSocket (no DB save)
                for cal_id in calendar_ids:
                    await manager.broadcast(json.dumps({
                        "type": "log",
                        "person_id": person_id,
                        "data": {
                            "calendar_id": cal_id,
                            "status": "checking",
                            "message": f"Checking reservation {cal_id}",
                        },
                    }))

                # ── Ensure Browser is Healthy (Self-healing for 24/7) ──
                if not self.browser or not self.browser.is_connected():
                    print("Shared browser disconnected or crashed. Restarting...")
                    try:
                        if self.browser: await self.browser.close()
                    except: pass
                    self.browser = await self.playwright.chromium.launch(
                        headless=settings.HEADLESS,
                        args=["--no-sandbox", "--disable-dev-shm-usage", "--disable-gpu"]
                    )

                # ── Launch a FRESH context for this person ──
                person_label = f"{person.firstname} {person.lastname}"
                bot = AppointmentBot(
                    headless=settings.HEADLESS, 
                    browser=self.browser,
                    person_label=person_label
                )
                await bot.init()

                # Prepare user data (same keys the bot expects)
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
                        "person_id": person_id,
                        "data": data,
                    }))

                # ── Run the monitor loop (same as reference script's main()) ──
                result = await bot.monitor_person(
                    settings.BASE_URL,
                    calendar_ids,
                    user_data,
                    status_callback,
                )

                # ── Process result ──
                if result.get("success"):
                    appointment = crud.create_appointment(
                        db,
                        person_id,
                        schemas.AppointmentBase(
                            calendar_id=result.get("calendar_id", ""),
                            appointment_date=result.get("details", {}).get("date", "Unknown"),
                            appointment_time=result.get("details", {}).get("time", "Unknown"),
                        ),
                        confirmation_code=result.get("details", {}).get("confirmation_code"),
                    )

                    crud.create_log(
                        db,
                        person_id,
                        schemas.MonitorLogBase(
                            calendar_id=result.get("calendar_id", ""),
                            status="booked",
                            message=f"Appointment booked! Confirmation: {appointment.confirmation_code or 'N/A'}",
                        ),
                    )

                    await manager.broadcast(json.dumps({
                        "type": "appointment_booked",
                        "person_id": person_id,
                        "data": {
                            "appointment_id": appointment.id,
                            "confirmation_code": appointment.confirmation_code,
                            "calendar_id": result.get("calendar_id"),
                        },
                    }))

                    # Stop monitoring after successful booking
                    await self.stop_monitoring(person_id)
                    crud.update_person(db, person_id, schemas.PersonUpdate(is_active=False))

                else:
                    status = "error" if "Error" in result.get("message", "") else "no_slots"
                    # Skip database log for error/no_slots
                    
                    await manager.broadcast(json.dumps({
                        "type": status,
                        "person_id": person_id,
                        "data": {
                            "message": result.get("message"),
                            "checked_calendars": result.get("checked_calendars", calendar_ids),
                        },
                    }))

        except Exception as e:
            error_msg = str(e)
            print(f"Error checking person {person_id}: {error_msg}")

            # Skip database log for system exception

            await manager.broadcast(json.dumps({
                "type": "error",
                "person_id": person_id,
                "data": {"message": error_msg},
            }))

        finally:
            if db:
                db.close()
            if bot:
                try:
                    await bot.close()
                except Exception:
                    pass

            # Schedule NEXT run if still active and not booked
            if person_id in self.active_jobs:
                delay = random.randint(120, 180)
                next_run = datetime.now() + timedelta(seconds=delay)
                
                print(f"Person {person_id}: Next check scheduled in {delay}s at {next_run.strftime('%H:%M:%S')}")
                
                self.scheduler.add_job(
                    self.check_person_appointments,
                    DateTrigger(run_date=next_run),
                    id=f"person_{person_id}",
                    args=[person_id],
                    replace_existing=True,
                    misfire_grace_time=3600,
                )


# Global monitor service instance
monitor_service = MonitorService()