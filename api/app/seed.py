"""Početni podaci za razvoj: `uv run python -m app.seed` (idempotentno)."""

from datetime import time
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.settings_store import BookingSettings
from app.db import get_session_factory
from app.models import (
    Employee,
    EmployeeService,
    EmployeeWorkingHours,
    Role,
    Service,
    Setting,
)

SERVICES = [
    # (naziv, opis, trajanje u minutima, cena u EUR)
    ("Haircut", "Classic haircut", 30, Decimal("15.00")),
    ("Beard Trim", "Shape & detail", 20, Decimal("10.00")),
    ("Haircut + Beard", "Complete grooming", 50, Decimal("22.00")),
]

EMPLOYEES = [
    # (ime, prezime, email, uloga)
    ("Marko", "Petrović", "marko@thecut.local", Role.barber),
    ("Nikola", "Jovanović", "nikola@thecut.local", Role.barber),
    ("Stefan", "Ilić", "stefan@thecut.local", Role.barber),
    ("Vlasnik", "The Cut", "owner@thecut.local", Role.admin),
]

# Ponedeljak-subota, pauza 13-14. Nedelja je neradna.
WORKING_INTERVALS = [(time(9, 0), time(13, 0)), (time(14, 0), time(17, 0))]
WORKING_WEEKDAYS = range(0, 6)


def seed(session: Session) -> None:
    for key, value in BookingSettings().model_dump().items():
        session.execute(
            insert(Setting).values(key=key, value=value).on_conflict_do_nothing(index_elements=["key"])
        )

    services = {}
    for name, description, minutes, price in SERVICES:
        service = session.scalar(select(Service).where(Service.name == name))
        if service is None:
            service = Service(
                name=name, description=description, duration_minutes=minutes, price=price
            )
            session.add(service)
        services[name] = service

    employees = []
    for first, last, email, role in EMPLOYEES:
        employee = session.scalar(select(Employee).where(Employee.email == email))
        if employee is None:
            employee = Employee(first_name=first, last_name=last, email=email, role=role)
            session.add(employee)
        employees.append(employee)
    session.flush()

    for employee in employees:
        if employee.role != Role.barber:
            continue
        for service in services.values():
            session.execute(
                insert(EmployeeService)
                .values(employee_id=employee.id, service_id=service.id)
                .on_conflict_do_nothing()
            )
        has_hours = session.scalar(
            select(EmployeeWorkingHours.id)
            .where(EmployeeWorkingHours.employee_id == employee.id)
            .limit(1)
        )
        if has_hours is None:
            for weekday in WORKING_WEEKDAYS:
                for start, end in WORKING_INTERVALS:
                    session.add(
                        EmployeeWorkingHours(
                            employee_id=employee.id, weekday=weekday, start_time=start, end_time=end
                        )
                    )


def main() -> None:
    with get_session_factory()() as session:
        seed(session)
        session.commit()
    print("Seed završen.")


if __name__ == "__main__":
    main()
