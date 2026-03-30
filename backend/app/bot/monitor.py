from app.database import SessionLocal
from app import crud, schemas
from app.bot.appointment_bot import AppointmentBot
from app.bot.browser_manager import browser_manager
from app.bot.fast_checker import check_calendar_fast
from app.core.config import settings
from app.api.websocket import manager
import asyncio
import time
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
        self._start_lock = asyncio.Lock()
        self.last_deep_check = {}   # reservation_id -> float (timestamp)
        self.refresh_needed = set() # IDs that need immediate cache refresh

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

    def trigger_refresh(self, reservation_id: int):
        """Signal the worker for this reservation to refresh its data from the DB immediately."""
        self.refresh_needed.add(int(reservation_id))
        print(f"[{reservation_id}] Signal received: Cache refresh triggered.")

    async def start_reservation_monitor(self, reservation_id: int):
        """Start a persistent background worker for a reservation."""
        reservation_id = int(reservation_id)
        async with self._start_lock:
            if reservation_id in self.active_tasks:
                prev_task = self.active_tasks[reservation_id]
                if not prev_task.done():
                    print(f"[{reservation_id}] Already has an active worker task.")
                    return False
                else:
                    self.active_tasks.pop(reservation_id, None)

            async def worker():
                print(f"[{reservation_id}] Worker loop started")
                await asyncio.sleep(random.uniform(1, 5))
                
                cached_data = None  # {person_id, calendar_id, person_label, full_person_data}
                last_db_refresh = 0
                refresh_interval = 120  # 2 minutes
                
                while not self.is_stopping:
                    try:
                        now = time.time()
                        
                        # Phase 1: Refresh DB data if needed (every 2 mins, first time, or if triggered)
                        force_refresh = reservation_id in self.refresh_needed
                        
                        if not cached_data or (now - last_db_refresh > refresh_interval) or force_refresh:
                            db = SessionLocal()
                            try:
                                reservation = crud.get_reservation(db, reservation_id)
                                if not reservation or not reservation.is_active:
                                    break
                                    
                                person = db.query(crud.models.Person).filter(
                                    crud.models.Person.reservation_id == reservation_id,
                                    crud.models.Person.status.in_(["pending", "in_progress"])
                                ).order_by(crud.models.Person.queue_position).first()
                                
                                if not person:
                                    # Terminate reservation if no one left
                                    print(f"[{reservation_id}] No pending persons left. Terminating monitor.")
                                    # Use the proper stop method to clean up browser context and tasks
                                    asyncio.create_task(self.stop_reservation_monitor(reservation_id))
                                    break
                                
                                cached_data = {
                                    "person_id": person.id,
                                    "calendar_id": reservation.calendar_id,
                                    "label": f"{person.firstname} {person.lastname}",
                                    "user_data": {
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
                                }
                                last_db_refresh = now
                                self.refresh_needed.discard(reservation_id)
                                
                                # Only log if it was manually triggered or first time
                                if force_refresh or last_db_refresh == now:
                                    print(f"[{reservation_id}] Memory cache refreshed from DB (Triggered: {force_refresh})")
                            finally:
                                db.close()

                        # Phase 2: Perform the check cycle
                        # We use the cached info to do browser check WITHOUT hitting DB
                        should_continue = await self.check_reservation_with_cache(reservation_id, cached_data)
                        if not should_continue:
                            # In case it failed or someone else booked it
                            cached_data = None 
                            # Don't immediate continue - ALWAYS sleep to prevent tight loops on errors
                        
                        # Success/Retry sleep
                        delay = random.uniform(3.5, 7.0)
                        await asyncio.sleep(delay)
                        
                    except asyncio.CancelledError:
                        break
                    except Exception as e:
                        print(f"[{reservation_id}] Worker system error: {e}")
                        import traceback
                        traceback.print_exc()
                        cached_data = None # Force refresh on error
                        await asyncio.sleep(15) # Longer sleep on unexpected crash
                
                self.active_tasks.pop(reservation_id, None)
                print(f"[{reservation_id}] Worker loop terminated")

            task = asyncio.create_task(worker(), name=f"res_worker_{reservation_id}")
            self.active_tasks[reservation_id] = task
            print(f"[{reservation_id}] Worker task created: {task.get_name()}")
            return True

    async def stop_reservation_monitor(self, reservation_id: int):
        """Cancel the background task for a specific reservation and update DB."""
        reservation_id = int(reservation_id)
        
        # 1. Update Database Status
        db = SessionLocal()
        try:
            crud.update_reservation(db, reservation_id, schemas.ReservationUpdate(is_active=False))
        finally:
            db.close()

        # 2. Stop Python Task
        task = self.active_tasks.pop(reservation_id, None)
        if task:
            if not task.done():
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            
            # 3. Clean up browser context
            await browser_manager.close_reservation_context(reservation_id)
            print(f"[{reservation_id}] Monitor stop sequence complete.")
            return True
        return False

    async def check_reservation_with_cache(self, reservation_id: int, cached: dict) -> bool:
        """
        Runs a check iteration using CACHED memory data to avoid DB SELECTs.
        Hits the DB ONLY when a slot is found or a status transition is needed.
        """
        try:
            calendar_id = cached["calendar_id"]
            person_label = cached["label"]
            person_id = cached["person_id"]

            # --- 1. Quick Probe (NO DB HIT) ---
            try:
                # Notify UI that we are starting a scan
                await manager.broadcast(json.dumps({
                    "type": "checking",
                    "reservation_id": reservation_id,
                    "person_id": person_id,
                    "data": {"person_name": person_label},
                }))

                # We already know do_deep_probe is False/experimental
                do_deep_probe = False 
                
                context = await browser_manager.get_context(reservation_id)
                is_available = await check_calendar_fast(context, calendar_id, reservation_id, deep_probe=do_deep_probe)
            except Exception as e:
                error_msg = str(e).lower()
                print(f"[{reservation_id}] ({person_label}) Probe error: {e}")
                
                # Notify UI about the error (important for server visibility)
                await manager.broadcast(json.dumps({
                    "type": "error",
                    "reservation_id": reservation_id,
                    "person_id": person_id,
                    "data": {"message": f"Probe error: {str(e)}", "person_name": person_label},
                }))

                if any(x in error_msg for x in ["closed", "not connected", "broken pipe", "not yet launched"]):
                    await browser_manager.close_reservation_context(reservation_id)
                    await asyncio.sleep(5)
                return True # Retry next loop

            if not is_available:
                # Still no slots. We optionally update manager via WS, but NO DB HIT.
                await manager.broadcast(json.dumps({
                    "type": "no_slots",
                    "reservation_id": reservation_id,
                    "person_id": person_id,
                    "data": {"message": "No slots available", "person_name": person_label},
                }))
                return True

            # --- 2. Slot Detected! ---
            # Phase 2a: Mark as in-progress immediately with a short-lived session
            db = SessionLocal()
            try:
                crud.mark_person_in_progress(db, person_id)
                # Notify UI about status change
                await manager.broadcast(json.dumps({
                    "type": "status_changed", 
                    "reservation_id": reservation_id,
                    "person_id": person_id,
                    "data": {"status": "in_progress", "person_name": person_label}
                }))
            finally:
                db.close()

            print(f"[{calendar_id}] SLOT! Starting full flow for {person_label}...")
            
            # Phase 2b: Long running browser operations (NO DB SESSION)
            try:
                page = await browser_manager.get_page(reservation_id)
                context = await browser_manager.get_context(reservation_id)
                bot = AppointmentBot(page=page, context=context, person_label=person_label)
                await bot.init()

                async def status_callback(event_type, data):
                    await manager.broadcast(json.dumps({
                        "type": event_type, "reservation_id": reservation_id,
                        "person_id": person_id, "data": data,
                    }))

                if isinstance(is_available, dict):
                    result = await bot.book_direct(settings.BASE_URL, calendar_id, cached["user_data"], is_available, status_callback)
                else:
                    result = await bot.monitor_person(settings.BASE_URL, [calendar_id], cached["user_data"], status_callback)
            except Exception as e:
                print(f"[{reservation_id}] Bot Execution Crash: {e}")
                # Reset person status if bot crashed BEFORE finishing
                db = SessionLocal()
                try:
                    crud.reset_person_status(db, person_id)
                    # Notify UI about reset
                    await manager.broadcast(json.dumps({
                        "type": "status_changed", 
                        "reservation_id": reservation_id,
                        "person_id": person_id,
                        "data": {"status": "pending", "person_name": person_label}
                    }))
                finally:
                    db.close()
                return True

            # Phase 2c: Handle result with a FRESH DB SESSION
            db = SessionLocal()
            try:
                if result.get("success"):
                    try:
                        appointment = crud.create_appointment(
                            db, person_id,
                            schemas.AppointmentBase(
                                calendar_id=calendar_id,
                                appointment_date=result.get("details", {}).get("date", "Unknown"),
                                appointment_time=result.get("details", {}).get("time", "Unknown"),
                            ),
                            confirmation_code=result.get("details", {}).get("confirmation_code")
                        )
                        crud.mark_person_completed(db, person_id)
                        print(f"[{reservation_id}] SUCCESS: Appointment saved to DB for {person_label}!")
                        
                        await manager.broadcast(json.dumps({
                            "type": "appointment_booked",
                            "reservation_id": reservation_id,
                            "person_id": person_id,
                            "data": {
                                "appointment_id": appointment.id,
                                "confirmation_code": appointment.confirmation_code,
                                "calendar_id": calendar_id,
                                "person_name": person_label,
                            },
                        }))
                        return False # Stop worker, need fresh person
                    except Exception as db_err:
                        # Critical error: Booking succeeded on site but failed to save in DB
                        print(f"[{reservation_id}] CRITICAL: Successfully booked but failed to save to DB: {db_err}")
                        # Retry DB save a few times with fresh sessions
                        for retry in range(3):
                            await asyncio.sleep(5)
                            print(f"[{reservation_id}] Retrying DB save (attempt {retry+1})...")
                            db_retry = SessionLocal()
                            try:
                                appointment = crud.create_appointment(
                                    db_retry, person_id,
                                    schemas.AppointmentBase(
                                        calendar_id=calendar_id,
                                        appointment_date=result.get("details", {}).get("date", "Unknown"),
                                        appointment_time=result.get("details", {}).get("time", "Unknown"),
                                    ),
                                    confirmation_code=result.get("details", {}).get("confirmation_code")
                                )
                                crud.mark_person_completed(db_retry, person_id)
                                print(f"[{reservation_id}] DB save recovered after retry.")
                                return False
                            except Exception as re_err:
                                print(f"[{reservation_id}] Retry {retry+1} failed: {re_err}")
                            finally:
                                db_retry.close()
                        
                        return False
                else:
                    if result.get("message") == "Captcha accepted but form has other errors":
                        # Move them to the bottom of the list instead of failing
                        crud.move_person_to_bottom(db, person_id)
                        print(f"[{reservation_id}] Person failed form validation: {result.get('details', {}).get('errors')}. Moving to bottom of the list.")
                        await manager.broadcast(json.dumps({
                            "type": "status_changed", 
                            "reservation_id": reservation_id,
                            "person_id": person_id,
                            "data": {"status": "pending", "person_name": person_label}
                        }))
                        return False # Causes the monitor to grab the next pending person
                    else:
                        crud.reset_person_status(db, person_id)
                        # Notify UI about reset
                        await manager.broadcast(json.dumps({
                            "type": "status_changed", 
                            "reservation_id": reservation_id,
                            "person_id": person_id,
                            "data": {"status": "pending", "person_name": person_label}
                        }))
                        return True
            finally:
                db.close()

        except Exception as e:
            print(f"Error in check_reservation_with_cache {reservation_id}: {e}")
            import traceback
            traceback.print_exc()
            return False # Force a fresh fetch next time


# Global monitor service instance
monitor_service = MonitorService()