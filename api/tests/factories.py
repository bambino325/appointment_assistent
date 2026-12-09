"""Pomoćne funkcije za pravljenje test podataka."""

from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.models import (
    Appointment,
    AppointmentStatus,
    BookedVia,
    Employee,
    EmployeeService,
    EmployeeTimeOff,
    EmployeeWorkingHours,
    Role,
    Service,
    Setting,
)

TZ = ZoneInfo("Europe/Belgrade")
BUFFER = timedelta(minutes=10)  # podrazumevani buffer

# Nedelja uveče; ponedeljak je 2026-12-07 (zima, UTC+1).
NOW = datetime(2026, 12, 6, 8, 0, tzinfo=UTC)
MONDAY = date(2026, 12, 7)
assert MONDAY.weekday() == 0

DEFAULT_HOURS = {
    weekday: [(time(9, 0), time(13, 0)), (time(14, 0), time(17, 0))] for weekday in range(5)
}


def local(day: date, hour: int, minute: int = 0) -> datetime:
    """Lokalno vreme salona kao UTC datetime."""
    return datetime(day.year, day.month, day.day, hour, minute, tzinfo=TZ).astimezone(UTC)


def make_service(
    db: Session, name: str = "Haircut", minutes: int = 30, price: str = "15.00", active: bool = True
) -> Service:
    service = Service(name=name, duration_minutes=minutes, price=Decimal(price), active=active)
    db.add(service)
    db.flush()
    return service


def make_employee(
    db: Session,
    name: str = "Marko",
    services: tuple[Service, ...] = (),
    hours: dict[int, list[tuple[time, time]]] | None = None,
    active: bool = True,
) -> Employee:
    employee = Employee(
        first_name=name,
        last_name="Test",
        email=f"{name.lower()}@test.local",
        role=Role.barber,
        active=active,
    )
    db.add(employee)
    db.flush()
    for service in services:
        db.add(EmployeeService(employee_id=employee.id, service_id=service.id))
    for weekday, intervals in (DEFAULT_HOURS if hours is None else hours).items():
        for start, end in intervals:
            db.add(
                EmployeeWorkingHours(
                    employee_id=employee.id, weekday=weekday, start_time=start, end_time=end
                )
            )
    db.flush()
    return employee


def make_time_off(db: Session, employee: Employee, start: datetime, end: datetime) -> None:
    db.add(EmployeeTimeOff(employee_id=employee.id, start_at=start, end_at=end))
    db.flush()


def set_setting(db: Session, key: str, value: object) -> None:
    db.merge(Setting(key=key, value=value))
    db.flush()


def make_appointment(
    db: Session,
    employee: Employee,
    service: Service,
    start: datetime,
    status: AppointmentStatus = AppointmentStatus.confirmed,
    hold_expires_at: datetime | None = None,
    reference: str | None = None,
) -> Appointment:
    end = start + timedelta(minutes=service.duration_minutes)
    appt = Appointment(
        booking_reference=reference or f"TC-T{start:%d%H%M}{employee.id}",
        employee_id=employee.id,
        service_id=service.id,
        price_snapshot=service.price,
        duration_snapshot=service.duration_minutes,
        customer_name=None if status == AppointmentStatus.held else "Test Customer",
        customer_email=None if status == AppointmentStatus.held else "c@test.local",
        booked_via=BookedVia.web,
        start_at=start,
        end_at=end,
        blocked_until=end + BUFFER,
        status=status,
        hold_expires_at=hold_expires_at,
    )
    db.add(appt)
    db.flush()
    return appt
