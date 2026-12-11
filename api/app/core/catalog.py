"""Katalog usluga i frizera (samo ono što sme da se pokaže mušteriji)."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.errors import NotFound
from app.models import Employee, EmployeeService, Role, Service

# Nazivi iz seed-a na srpskom, da ih model ne prevodi sam (isto što web/lib/format.ts).
_SERBIAN_NAMES = {"Haircut": "Šišanje", "Beard Trim": "Brada", "Haircut + Beard": "Šišanje + brada"}


def serbian_name(name: str) -> str:
    """Nepoznat naziv (npr. usluga dodata u panelu) ostaje kakav jeste."""
    return _SERBIAN_NAMES.get(name, name)


def list_services(session: Session) -> list[Service]:
    return list(session.scalars(select(Service).where(Service.active.is_(True)).order_by(Service.id)))


def list_employees(session: Session, service_id: int) -> list[Employee]:
    service = session.get(Service, service_id)
    if service is None or not service.active:
        raise NotFound("Usluga ne postoji ili nije aktivna")
    return list(
        session.scalars(
            select(Employee)
            .join(EmployeeService, EmployeeService.employee_id == Employee.id)
            .where(
                EmployeeService.service_id == service_id,
                Employee.active.is_(True),
                Employee.role == Role.barber,
            )
            .order_by(Employee.id)
        )
    )
