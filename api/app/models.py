"""ORM modeli (šema je opisana u Project_plan.MD)."""

import enum
from datetime import date, datetime, time
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    SmallInteger,
    String,
    Text,
    Time,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import ExcludeConstraint, JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db import Base


def _enum(cls: type[enum.Enum], name: str) -> SAEnum:
    """PG enum čije su vrednosti string vrednosti člana (ne imena)."""
    return SAEnum(cls, name=name, values_callable=lambda e: [m.value for m in e])


class Role(enum.StrEnum):
    admin = "admin"
    barber = "barber"


class AppointmentStatus(enum.StrEnum):
    held = "held"
    confirmed = "confirmed"
    cancelled = "cancelled"
    completed = "completed"
    no_show = "no_show"


class BookedVia(enum.StrEnum):
    web = "web"
    email = "email"
    whatsapp = "whatsapp"
    phone = "phone"
    staff = "staff"


class NotifyVia(enum.StrEnum):
    email = "email"
    whatsapp = "whatsapp"
    sms = "sms"


class NotificationStatus(enum.StrEnum):
    pending = "pending"
    sent = "sent"
    failed = "failed"


class WaitlistStatus(enum.StrEnum):
    waiting = "waiting"
    offered = "offered"
    accepted = "accepted"
    expired = "expired"
    cancelled = "cancelled"


class Employee(Base):
    __tablename__ = "employees"

    id: Mapped[int] = mapped_column(primary_key=True)
    first_name: Mapped[str] = mapped_column(String(100))
    last_name: Mapped[str] = mapped_column(String(100))
    email: Mapped[str] = mapped_column(String(255), unique=True)
    # Nullable do faze 4 (login panela).
    password_hash: Mapped[str | None] = mapped_column(String(255))
    role: Mapped[Role] = mapped_column(_enum(Role, "employee_role"))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    services: Mapped[list["Service"]] = relationship(
        secondary="employee_services", back_populates="employees"
    )


class Service(Base):
    __tablename__ = "services"
    __table_args__ = (CheckConstraint("duration_minutes > 0", name="services_duration_positive"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True)
    description: Mapped[str | None] = mapped_column(Text)
    duration_minutes: Mapped[int] = mapped_column(Integer)
    price: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    active: Mapped[bool] = mapped_column(Boolean, server_default=text("true"))

    employees: Mapped[list[Employee]] = relationship(
        secondary="employee_services", back_populates="services"
    )


class EmployeeService(Base):
    __tablename__ = "employee_services"

    employee_id: Mapped[int] = mapped_column(
        ForeignKey("employees.id", ondelete="CASCADE"), primary_key=True
    )
    service_id: Mapped[int] = mapped_column(
        ForeignKey("services.id", ondelete="CASCADE"), primary_key=True
    )


class EmployeeWorkingHours(Base):
    """Više redova za isti dan znači pauzu između intervala."""

    __tablename__ = "employee_working_hours"
    __table_args__ = (
        CheckConstraint("weekday BETWEEN 0 AND 6", name="working_hours_weekday_range"),
        CheckConstraint("end_time > start_time", name="working_hours_end_after_start"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"))
    weekday: Mapped[int] = mapped_column(SmallInteger)  # 0 = ponedeljak
    start_time: Mapped[time] = mapped_column(Time)  # lokalno vreme salona
    end_time: Mapped[time] = mapped_column(Time)


class EmployeeTimeOff(Base):
    __tablename__ = "employee_time_off"
    __table_args__ = (CheckConstraint("end_at > start_at", name="time_off_end_after_start"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id", ondelete="CASCADE"))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    reason: Mapped[str | None] = mapped_column(String(255))


class Setting(Base):
    __tablename__ = "settings"

    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[Any] = mapped_column(JSONB)


class Appointment(Base):
    __tablename__ = "appointments"
    __table_args__ = (
        CheckConstraint("end_at > start_at AND blocked_until >= end_at", name="appointments_range"),
        # Hold još nema podatke o mušteriji; potvrđeni termin mora imati ime i kontakt.
        CheckConstraint(
            "status = 'held' OR (customer_name IS NOT NULL "
            "AND (customer_email IS NOT NULL OR customer_phone IS NOT NULL))",
            name="appointments_customer_contact",
        ),
        # Dva aktivna termina istog frizera ne smeju da se preklope (buffer je uračunat).
        ExcludeConstraint(
            ("employee_id", "="),
            (text("tstzrange(start_at, blocked_until)"), "&&"),
            name="appointments_no_overlap",
            using="gist",
            where=text("status IN ('held', 'confirmed')"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    booking_reference: Mapped[str] = mapped_column(String(20), unique=True)
    employee_id: Mapped[int] = mapped_column(ForeignKey("employees.id"))
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    price_snapshot: Mapped[Decimal] = mapped_column(Numeric(10, 2))
    duration_snapshot: Mapped[int] = mapped_column(Integer)
    customer_name: Mapped[str | None] = mapped_column(String(200))
    customer_email: Mapped[str | None] = mapped_column(String(255))
    # Ne koristi se: kontakt mušterije je samo email (odluka 11.12.2026). Kolona ostaje da ne treba migracija.
    customer_phone: Mapped[str | None] = mapped_column(String(20))  # E.164
    booked_via: Mapped[BookedVia] = mapped_column(_enum(BookedVia, "booked_via"))
    notify_via: Mapped[NotifyVia | None] = mapped_column(_enum(NotifyVia, "notify_via"))
    start_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    end_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # kraj usluge
    blocked_until: Mapped[datetime] = mapped_column(DateTime(timezone=True))  # end_at + buffer
    status: Mapped[AppointmentStatus] = mapped_column(
        _enum(AppointmentStatus, "appointment_status")
    )
    hold_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    management_token_hash: Mapped[str | None] = mapped_column(String(64))
    rescheduled_from_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    employee: Mapped[Employee] = relationship()
    service: Mapped[Service] = relationship()


class VerificationCode(Base):
    __tablename__ = "verification_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    contact: Mapped[str] = mapped_column(String(255))
    code_hash: Mapped[str] = mapped_column(String(64))
    purpose: Mapped[str] = mapped_column(String(50))
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))


class Conversation(Base):
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("channel", "external_id", name="conversations_channel_ext"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    channel: Mapped[str] = mapped_column(String(30))
    external_id: Mapped[str] = mapped_column(String(255))
    contact: Mapped[str | None] = mapped_column(String(255))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Message(Base):
    __tablename__ = "messages"

    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(
        ForeignKey("conversations.id", ondelete="CASCADE")
    )
    role: Mapped[str] = mapped_column(String(20))
    content: Mapped[Any] = mapped_column(JSONB)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Notification(Base):
    """Outbox + zakazani podsetnici."""

    __tablename__ = "notifications"

    id: Mapped[int] = mapped_column(primary_key=True)
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    recipient: Mapped[str] = mapped_column(String(255))
    channel: Mapped[NotifyVia] = mapped_column(_enum(NotifyVia, "notification_channel"))
    template: Mapped[str] = mapped_column(String(100))
    payload: Mapped[Any] = mapped_column(JSONB)
    status: Mapped[NotificationStatus] = mapped_column(
        _enum(NotificationStatus, "notification_status"),
        server_default=NotificationStatus.pending.value,
    )
    attempts: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    send_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class WaitlistEntry(Base):
    __tablename__ = "waitlist_entries"

    id: Mapped[int] = mapped_column(primary_key=True)
    service_id: Mapped[int] = mapped_column(ForeignKey("services.id"))
    employee_id: Mapped[int | None] = mapped_column(ForeignKey("employees.id"))
    date_from: Mapped[date] = mapped_column(Date)
    date_to: Mapped[date] = mapped_column(Date)
    time_pref: Mapped[Any | None] = mapped_column(JSONB)  # {"not_before": "17:00", ...}
    contact_name: Mapped[str | None] = mapped_column(String(200))
    contact_email: Mapped[str | None] = mapped_column(String(255))
    contact_phone: Mapped[str | None] = mapped_column(String(20))  # ne koristi se, vidi customer_phone
    status: Mapped[WaitlistStatus] = mapped_column(
        _enum(WaitlistStatus, "waitlist_status"), server_default=WaitlistStatus.waiting.value
    )
    offered_appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"))
    offer_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
