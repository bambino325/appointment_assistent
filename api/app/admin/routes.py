"""Panel API (`/panel`): frizer vidi svoj raspored, admin upravlja svime.

Pravila su u `app/core/staff.py`; ovde su autorizacija, validacija ulaza i komit.
"""

from datetime import date, datetime, timedelta
from functools import lru_cache
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.admin.auth import authenticate, create_token, current_employee, require_admin
from app.admin.schemas import (
    EmployeeIn,
    EmployeePatch,
    LoginIn,
    ServiceIn,
    ServicePatch,
    TimeOffIn,
    WorkingHoursIn,
)
from app.channels.ratelimit import RateLimiter
from app.config import get_settings
from app.core import staff
from app.core.errors import InvalidInput, InvalidState, NotFound
from app.core.serialize import booking_dict, local_iso
from app.core.settings_store import load_booking_settings
from app.db import get_db, get_session_factory
from app.models import (
    Appointment,
    AppointmentStatus,
    Employee,
    EmployeeTimeOff,
    EmployeeWorkingHours,
    Role,
    Service,
)
from app.notifications import deliver_outbox
from app.routers.public import get_now

router = APIRouter(prefix="/panel", tags=["panel"])
admin_router = APIRouter(dependencies=[Depends(require_admin)])


@lru_cache
def get_login_limiter() -> RateLimiter:
    return RateLimiter(get_settings().panel_login_per_minute)


# ---------- prijava ----------


@router.post("/login")
def login(
    body: LoginIn,
    request: Request,
    db: Session = Depends(get_db),
    limiter: RateLimiter = Depends(get_login_limiter),
) -> dict[str, Any]:
    client_ip = request.client.host if request.client else "unknown"
    email = body.email.strip().lower()
    if not (limiter.allow(f"ip:{client_ip}") and limiter.allow(f"email:{email}")):
        raise HTTPException(429, "Previše pokušaja prijave. Sačekajte minut.")
    employee = authenticate(db, email, body.password)
    if employee is None:
        raise HTTPException(401, "Pogrešan email ili lozinka.")
    return {"token": create_token(employee), "user": _user(employee)}


@router.get("/me")
def me(employee: Employee = Depends(current_employee)) -> dict[str, Any]:
    return _user(employee)


# ---------- raspored ----------


@router.get("/schedule")
def get_schedule(
    day: date | None = None,
    view: Literal["day", "week"] = "day",
    barber_id: int | None = None,
    user: Employee = Depends(current_employee),
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
) -> dict[str, Any]:
    if user.role == Role.barber:
        if barber_id not in (None, user.id):
            raise HTTPException(403, "Možete videti samo svoj raspored.")
        barber_id = user.id
    settings = load_booking_settings(db)
    day = day or now.astimezone(settings.tz).date()
    date_from = day - timedelta(days=day.weekday()) if view == "week" else day
    date_to = date_from + timedelta(days=6) if view == "week" else date_from

    query = select(Employee).where(Employee.role == Role.barber).order_by(Employee.id)
    if barber_id is not None:
        query = query.where(Employee.id == barber_id)
    barbers = list(db.scalars(query))
    ids = [b.id for b in barbers]
    appointments, time_off = staff.schedule(db, ids, date_from, date_to)
    # Neaktivan frizer se prikazuje samo ako u tom rasponu ima termine.
    busy = {a.employee_id for a in appointments}
    barbers = [b for b in barbers if b.active or b.id in busy]
    shown = {b.id for b in barbers}

    return {
        "date_from": date_from.isoformat(),
        "date_to": date_to.isoformat(),
        "today": now.astimezone(settings.tz).date().isoformat(),
        "barbers": [{"id": b.id, "name": b.first_name, "active": b.active} for b in barbers],
        "working_hours": [
            _interval(row) for b in barbers for row in staff.working_hours(db, b.id)
        ],
        "time_off": [_time_off(t, settings.tz) for t in time_off if t.employee_id in shown],
        "appointments": [_appointment(db, a, user, now, settings.tz) for a in appointments],
    }


# ---------- termini (admin) ----------


@admin_router.post("/appointments/{appointment_id}/no-show")
def no_show(
    appointment_id: int,
    user: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
) -> dict[str, Any]:
    appt = staff.mark_no_show(db, appointment_id, now=now)
    db.commit()
    return _appointment(db, appt, user, now, load_booking_settings(db).tz)


@admin_router.post("/appointments/{appointment_id}/cancel")
def cancel_appointment(
    appointment_id: int,
    user: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
    factory: sessionmaker[Session] = Depends(get_session_factory),
) -> dict[str, Any]:
    appt, customer_notified = staff.cancel_by_staff(db, appointment_id, now=now)
    db.commit()
    deliver_outbox(factory)
    return {
        "appointment": _appointment(db, appt, user, now, load_booking_settings(db).tz),
        "customer_notified": customer_notified,
    }


# ---------- usluge ----------


@admin_router.get("/services")
def list_services(db: Session = Depends(get_db)) -> dict[str, Any]:
    return {"services": [_service(s) for s in db.scalars(select(Service).order_by(Service.id))]}


@admin_router.post("/services", status_code=201)
def create_service(body: ServiceIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    service = Service(
        name=body.name,
        description=body.description or None,
        duration_minutes=body.duration_minutes,
        price=body.price_eur,
        active=True,
    )
    db.add(service)
    _commit_unique(db, "Usluga sa tim nazivom već postoji")
    return _service(service)


@admin_router.patch("/services/{service_id}")
def update_service(
    service_id: int, body: ServicePatch, db: Session = Depends(get_db)
) -> dict[str, Any]:
    service = db.get(Service, service_id)
    if service is None:
        raise NotFound("Usluga ne postoji")
    changes = body.model_dump(exclude_unset=True)
    if "price_eur" in changes:
        changes["price"] = changes.pop("price_eur")
    if "description" in changes:
        changes["description"] = changes["description"] or None
    for key, value in changes.items():
        setattr(service, key, value)
    _commit_unique(db, "Usluga sa tim nazivom već postoji")
    return _service(service)


# ---------- osoblje ----------


@admin_router.get("/employees")
def list_employees(db: Session = Depends(get_db)) -> dict[str, Any]:
    employees = db.scalars(
        select(Employee).options(selectinload(Employee.services)).order_by(Employee.id)
    )
    return {"employees": [_employee(e) for e in employees]}


@admin_router.post("/employees", status_code=201)
def create_employee(body: EmployeeIn, db: Session = Depends(get_db)) -> dict[str, Any]:
    """Nalog nema lozinku dok se ne postavi komandom `app.admin.set_password`."""
    if body.role == Role.admin and body.service_ids:
        raise InvalidInput("Administratoru se ne dodeljuju usluge")
    employee = Employee(
        first_name=body.first_name,
        last_name=body.last_name,
        email=body.email,
        role=body.role,
        active=True,
        services=_services_by_id(db, body.service_ids),
    )
    db.add(employee)
    _commit_unique(db, "Nalog sa tim emailom već postoji")
    return _employee(employee)


@admin_router.patch("/employees/{employee_id}")
def update_employee(
    employee_id: int,
    body: EmployeePatch,
    user: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
) -> dict[str, Any]:
    employee = db.get(Employee, employee_id)
    if employee is None:
        raise NotFound("Nalog ne postoji")
    changes = body.model_dump(exclude_unset=True)
    deactivating = changes.get("active") is False and employee.active
    if deactivating and employee.id == user.id:
        raise InvalidState("Ne možete deaktivirati sopstveni nalog")
    service_ids = changes.pop("service_ids", None)
    if service_ids is not None:
        if employee.role == Role.admin and service_ids:
            raise InvalidInput("Administratoru se ne dodeljuju usluge")
        employee.services = _services_by_id(db, service_ids)
    for key, value in changes.items():
        setattr(employee, key, value)
    _commit_unique(db, "Nalog sa tim emailom već postoji")

    conflicts = staff.upcoming_appointments(db, employee.id, now=now) if deactivating else []
    tz = load_booking_settings(db).tz
    return {
        **_employee(employee),
        "conflicts": [_appointment(db, a, user, now, tz) for a in conflicts],
    }


# ---------- radno vreme i odsustva ----------


@admin_router.get("/employees/{employee_id}/availability")
def get_availability(
    employee_id: int, db: Session = Depends(get_db), now: datetime = Depends(get_now)
) -> dict[str, Any]:
    staff.get_barber(db, employee_id)
    tz = load_booking_settings(db).tz
    return {
        "working_hours": [_interval(r) for r in staff.working_hours(db, employee_id)],
        "time_off": [_time_off(t, tz) for t in staff.upcoming_time_off(db, employee_id, now=now)],
    }


@admin_router.put("/employees/{employee_id}/working-hours")
def put_working_hours(
    employee_id: int,
    body: WorkingHoursIn,
    user: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
) -> dict[str, Any]:
    conflicts = staff.replace_working_hours(
        db,
        employee_id,
        [(i.weekday, i.start_time, i.end_time) for i in body.intervals],
        now=now,
    )
    db.commit()
    tz = load_booking_settings(db).tz
    return {
        "working_hours": [_interval(r) for r in staff.working_hours(db, employee_id)],
        "conflicts": [_appointment(db, a, user, now, tz) for a in conflicts],
    }


@admin_router.post("/employees/{employee_id}/time-off", status_code=201)
def create_time_off(
    employee_id: int,
    body: TimeOffIn,
    user: Employee = Depends(require_admin),
    db: Session = Depends(get_db),
    now: datetime = Depends(get_now),
) -> dict[str, Any]:
    tz = load_booking_settings(db).tz
    start_at = body.start_at if body.start_at.tzinfo else body.start_at.replace(tzinfo=tz)
    end_at = body.end_at if body.end_at.tzinfo else body.end_at.replace(tzinfo=tz)
    item, conflicts = staff.add_time_off(db, employee_id, start_at, end_at, body.reason, now=now)
    db.commit()
    return {
        "time_off": _time_off(item, tz),
        "conflicts": [_appointment(db, a, user, now, tz) for a in conflicts],
    }


@admin_router.delete("/time-off/{time_off_id}", status_code=204)
def remove_time_off(time_off_id: int, db: Session = Depends(get_db)) -> None:
    staff.delete_time_off(db, time_off_id)
    db.commit()


# ---------- pomoćne ----------


def _user(employee: Employee) -> dict[str, Any]:
    return {"id": employee.id, "first_name": employee.first_name, "role": employee.role.value}


def _appointment(
    db: Session, appt: Appointment, user: Employee, now: datetime, tz
) -> dict[str, Any]:
    admin = user.role == Role.admin
    return {
        **booking_dict(appt, db, tz, with_customer=True),
        "id": appt.id,
        "barber_id": appt.employee_id,
        "can_cancel": admin and appt.status == AppointmentStatus.confirmed and appt.end_at > now,
        "can_mark_no_show": admin
        and appt.status in (AppointmentStatus.confirmed, AppointmentStatus.completed)
        and appt.start_at <= now,
    }


def _service(service: Service) -> dict[str, Any]:
    return {
        "id": service.id,
        "name": service.name,
        "description": service.description,
        "duration_minutes": service.duration_minutes,
        "price_eur": float(service.price),
        "active": service.active,
    }


def _employee(employee: Employee) -> dict[str, Any]:
    return {
        "id": employee.id,
        "first_name": employee.first_name,
        "last_name": employee.last_name,
        "email": employee.email,
        "role": employee.role.value,
        "active": employee.active,
        "service_ids": sorted(s.id for s in employee.services),
        "can_login": employee.password_hash is not None,
    }


def _interval(row: EmployeeWorkingHours) -> dict[str, Any]:
    return {
        "barber_id": row.employee_id,
        "weekday": row.weekday,
        "start_time": f"{row.start_time:%H:%M}",
        "end_time": f"{row.end_time:%H:%M}",
    }


def _time_off(item: EmployeeTimeOff, tz) -> dict[str, Any]:
    return {
        "id": item.id,
        "barber_id": item.employee_id,
        "start_at": local_iso(item.start_at, tz),
        "end_at": local_iso(item.end_at, tz),
        "reason": item.reason,
    }


def _services_by_id(db: Session, ids: list[int]) -> list[Service]:
    services = list(db.scalars(select(Service).where(Service.id.in_(set(ids)))))
    if len(services) != len(set(ids)):
        raise InvalidInput("Neka od izabranih usluga ne postoji")
    return services


def _commit_unique(db: Session, message: str) -> None:
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if getattr(exc.orig, "sqlstate", None) == "23505":  # unique_violation
            raise InvalidState(message) from exc
        raise


router.include_router(admin_router)
