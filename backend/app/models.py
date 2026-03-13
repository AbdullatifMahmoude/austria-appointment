from sqlalchemy import Column, Integer, String, Boolean, DateTime, Text, ForeignKey, JSON
from sqlalchemy.orm import relationship
from datetime import datetime
from app.database import Base


class Reservation(Base):
    __tablename__ = "reservations"

    id = Column(Integer, primary_key=True, index=True)
    calendar_id = Column(String(50), unique=True, nullable=False)  # e.g., "44279679"
    name = Column(String(200), nullable=False)  # e.g., "Master/PhD"
    is_active = Column(Boolean, default=False)  # bot runs only when True
    created_at = Column(DateTime, default=datetime.utcnow)

    # Relationships
    persons = relationship("Person", back_populates="reservation", cascade="all, delete-orphan")


class Person(Base):
    __tablename__ = "persons"

    id = Column(Integer, primary_key=True, index=True)
    created_at = Column(DateTime, default=datetime.utcnow)
    updated_at = Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

    # Reservation assignment
    reservation_id = Column(Integer, ForeignKey("reservations.id"), nullable=True)
    queue_position = Column(Integer, default=0)  # lower = higher priority
    status = Column(String(20), default="pending")  # pending, in_progress, completed, failed

    # Personal Info
    lastname = Column(String(100), nullable=False)
    firstname = Column(String(100), nullable=False)
    date_of_birth = Column(String(20), nullable=False)  # DD/MM/YYYY
    sex = Column(String(10), nullable=False)  # 1=Male, 2=Female
    street = Column(String(200), nullable=False)
    postcode = Column(String(20), nullable=False)
    city = Column(String(100), nullable=False)
    country = Column(String(10), nullable=False)  # Country code
    telephone = Column(String(50), nullable=False)
    email = Column(String(100), nullable=False, unique=True)

    # Birth Info
    lastname_at_birth = Column(String(100), nullable=True)
    nationality_at_birth = Column(String(10), nullable=True)
    country_of_birth = Column(String(10), nullable=True)
    place_of_birth = Column(String(100), nullable=True)
    nationality_for_application = Column(String(10), nullable=False)

    # Passport Info
    traveldocument_number = Column(String(50), nullable=False, unique=True)
    traveldocument_date_of_issue = Column(String(20), nullable=False)
    traveldocument_valid_until = Column(String(20), nullable=False)
    traveldocument_issuing_authority = Column(String(10), nullable=False)

    # Relationships
    reservation = relationship("Reservation", back_populates="persons")
    logs = relationship("MonitorLog", back_populates="person", cascade="all, delete-orphan")
    appointments = relationship("Appointment", back_populates="person", cascade="all, delete-orphan")


class MonitorLog(Base):
    __tablename__ = "monitor_logs"

    id = Column(Integer, primary_key=True, index=True)
    person_id = Column(Integer, ForeignKey("persons.id"))
    timestamp = Column(DateTime, default=datetime.utcnow)
    calendar_id = Column(String(50))
    status = Column(String(50))  # "checking", "found", "booked", "error", "no_slots"
    message = Column(Text)
    screenshot_path = Column(String(500), nullable=True)

    person = relationship("Person", back_populates="logs")


class Appointment(Base):
    __tablename__ = "appointments"

    id = Column(Integer, primary_key=True, index=True)
    person_id = Column(Integer, ForeignKey("persons.id"))
    calendar_id = Column(String(50))
    appointment_date = Column(String(50))
    appointment_time = Column(String(50))
    booked_at = Column(DateTime, default=datetime.utcnow)
    confirmation_code = Column(String(100), nullable=True)
    status = Column(String(20), default="confirmed")  # confirmed, cancelled, completed

    person = relationship("Person", back_populates="appointments")


class SystemConfig(Base):
    __tablename__ = "system_config"

    id = Column(Integer, primary_key=True)
    key = Column(String(100), unique=True)
    value = Column(Text)