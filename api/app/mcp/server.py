"""MCP server sa booking alatima. Tanak sloj: validacija ulaza, poziv `app/core`, JSON izlaz.

Svaki poziv alata je jedna transakcija. Greške booking logike se vraćaju modelu kao
`[kod] poruka` da može da objasni mušteriji šta je pošlo naopako.
"""

import logging
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import UTC, date, datetime, time
from typing import Annotated, Any

from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from pydantic import Field
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.core import catalog, verification, waitlist
from app.core.availability import TimePreference, find_available_slots, utc_now
from app.core.booking import (
    cancel_booking,
    confirm_booking,
    hold_slot,
    reschedule_booking,
)
from app.core.datetime_parse import resolve_datetime
from app.core.errors import BookingError, InvalidInput
from app.core.serialize import booking_dict as _booking
from app.core.serialize import local_iso as _local_iso
from app.core.settings_store import load_booking_settings
from app.db import get_session_factory
from app.models import Appointment, Employee, Service
from app.notifications import queue_booking_email, send_pending

log = logging.getLogger(__name__)
MAX_RANGE_DAYS = 31
MAX_SLOTS = 20

INSTRUCTIONS = (
    "Alati za zakazivanje termina u frizerskom salonu The Cut. Sve vreme je lokalno "
    "(Europe/Belgrade). Dostupnost računa isključivo alat find_available_slots."
)


def create_server(
    session_factory: sessionmaker[Session] | None = None,
    clock: Callable[[], datetime] | None = None,
    send_notifications: bool = True,
) -> FastMCP:
    factory = session_factory or get_session_factory()
    now_fn = clock or utc_now
    mcp = FastMCP("the-cut-booking", instructions=INSTRUCTIONS)

    @contextmanager
    def unit_of_work() -> Iterator[Session]:
        with factory() as session:
            try:
                yield session
                session.commit()
            except BookingError as exc:
                session.rollback()
                raise ToolError(f"[{exc.code}] {exc.message}") from exc
            except BaseException:
                session.rollback()
                raise

    def flush_outbox() -> None:
        """Best effort: mejl treba odmah da stigne u Mailpit (worker dolazi u fazi 5)."""
        if not send_notifications:
            return
        try:
            with factory() as session:
                send_pending(session)
                session.commit()
        except Exception:  # noqa: BLE001
            log.exception("Slanje obaveštenja nije uspelo")

    # ---------- katalog ----------

    @mcp.tool
    def list_services() -> dict:
        """List the services the salon offers, with duration (minutes) and price (EUR)."""
        with unit_of_work() as s:
            return {
                "services": [
                    {
                        "id": x.id,
                        "name": x.name,
                        "name_sr": catalog.serbian_name(x.name),
                        "description": x.description,
                        "duration_minutes": x.duration_minutes,
                        "price_eur": float(x.price),
                    }
                    for x in catalog.list_services(s)
                ]
            }

    @mcp.tool
    def list_employees(service_id: int) -> dict:
        """List the barbers who perform a given service."""
        with unit_of_work() as s:
            return {
                "barbers": [
                    {"id": e.id, "name": e.first_name} for e in catalog.list_employees(s, service_id)
                ]
            }

    @mcp.tool(name="resolve_datetime")
    def resolve_datetime_text(
        text: Annotated[str, Field(description="The customer's own words about when, copied exactly as written")],
    ) -> dict:
        """Turn the customer's date/time wording into exact dates and a time window.
        ALWAYS use this for relative words (today, tomorrow, weekdays, "after 5", morning,
        afternoon...) instead of computing dates yourself. Pass the customer's words
        unchanged; never add or invent times they did not say."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
        today = now_fn().astimezone(settings.tz).date()
        found = resolve_datetime(text, today)
        return {
            "today": today.isoformat(),
            "today_weekday": today.strftime("%A"),
            "date_from": found.date_from.isoformat() if found.date_from else None,
            "date_to": found.date_to.isoformat() if found.date_to else None,
            "not_before": _hhmm(found.not_before),
            "not_after": _hhmm(found.not_after),
            "understood": found.matched,
            "note": None if found.matched else "Nothing understood; ask the customer for a day.",
        }

    # ---------- dostupnost i rezervacija ----------

    @mcp.tool(name="find_available_slots")
    def find_available_slots_tool(
        service_id: int,
        date_from: Annotated[str, Field(description="First day, YYYY-MM-DD")],
        date_to: Annotated[str | None, Field(description="Last day, YYYY-MM-DD; default = date_from")] = None,
        barber_id: Annotated[int | None, Field(description="Barber id from list_employees. Set it when the customer named a barber; omit for any barber")] = None,
        not_before: Annotated[str | None, Field(description="Earliest start, HH:MM")] = None,
        not_after: Annotated[str | None, Field(description="Latest start, HH:MM")] = None,
        limit: Annotated[int, Field(description="Max slots to return", ge=1, le=MAX_SLOTS)] = 6,
    ) -> dict:
        """Find free appointment slots (earliest first). Only offer slots returned here."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
            start_day = _parse_date(date_from)
            end_day = _parse_date(date_to) if date_to else start_day
            if (end_day - start_day).days > MAX_RANGE_DAYS:
                raise InvalidInput(f"Raspon može biti najviše {MAX_RANGE_DAYS} dana")
            pref = TimePreference(_parse_time(not_before), _parse_time(not_after))
            slots = find_available_slots(
                s,
                service_id,
                barber_id,
                start_day,
                end_day,
                pref=pref,
                limit=limit,
                now=now_fn(),
                settings=settings,
            )
            names = _employee_names(s, {x.employee_id for x in slots})
            return {
                "slots": [
                    {
                        "barber_id": x.employee_id,
                        "barber": names[x.employee_id],
                        "start_at": _local_iso(x.start_at, settings.tz),
                        "ends_at": _local_iso(x.end_at, settings.tz),
                        "weekday": x.start_at.astimezone(settings.tz).strftime("%A"),
                    }
                    for x in slots
                ],
                "note": None
                if slots
                else "No free slots. If the customer already asked to be put on the waiting list "
                "and gave their name and contact, you MUST call the join_waitlist tool now "
                "(saying it in text does nothing); otherwise offer other days or the waiting list.",
            }

    @mcp.tool(name="hold_slot")
    def hold_slot_tool(
        service_id: int,
        barber_id: int,
        start_at: Annotated[str, Field(description="Exact start_at value of a slot from find_available_slots")],
    ) -> dict:
        """First step of a NEW booking: temporarily reserve a slot (5 minutes). Does NOT confirm
        it. Never use this to move an existing booking (use reschedule_booking)."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
            hold = hold_slot(
                s, service_id, barber_id, _parse_datetime(start_at, settings.tz), now=now_fn()
            )
            return {
                "hold_id": hold.id,
                "expires_at": _local_iso(hold.hold_expires_at, settings.tz),
                "booking": _booking(hold, s, settings.tz),
                "next_step": "Show the customer the details and ask for explicit confirmation.",
            }

    @mcp.tool(name="confirm_booking")
    def confirm_booking_tool(
        hold_id: int,
        customer_name: str,
        email: str | None = None,
        phone: str | None = None,
    ) -> dict:
        """Confirm a NEW booking from hold_slot. Call ONLY after the customer explicitly said yes.
        Needs the customer's name and at least one of email or phone. Never use this to move
        an existing booking."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
            result = confirm_booking(s, hold_id, customer_name, email, phone, now=now_fn())
            queue_booking_email(s, result.appointment, result.management_token, settings.tz)
            payload = {
                "booking": _booking(result.appointment, s, settings.tz, with_customer=True),
                "management_token": result.management_token,
                "manage_url": _manage_url(result.management_token),
                "note": "Tell the customer the booking_reference. If they gave an email, a "
                "confirmation with a link to manage the booking was emailed. Keep "
                "management_token and manage_url private.",
            }
        flush_outbox()
        return payload

    # ---------- upravljanje postojećom rezervacijom ----------

    @mcp.tool
    def request_verification(
        booking_reference: str,
        contact: Annotated[str, Field(description="Email or phone used when booking")],
    ) -> dict:
        """Send a 6-digit code to the contact on the booking (for customers without a link)."""
        with unit_of_work() as s:
            verification.request_verification(s, booking_reference, contact, now=now_fn())
        flush_outbox()
        return {"message": "If the contact matches the booking, a code was sent (valid 10 minutes)."}

    @mcp.tool
    def verify_code(booking_reference: str, contact: str, code: str) -> dict:
        """Check the 6-digit code. On success returns an access_token for this booking."""
        with factory() as s:
            grant = verification.verify_code(s, booking_reference, contact, code, now=now_fn())
            s.commit()  # i neuspeo pokušaj se broji
        if grant is None:
            raise ToolError("[not_authorized] Wrong or expired code")
        return {"access_token": grant, "valid_minutes": 15}

    @mcp.tool
    def get_booking(
        booking_reference: str,
        access_token: Annotated[str, Field(description="Management token from the booking link, or token from verify_code")],
    ) -> dict:
        """Show one booking. Requires access_token."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
            appt = verification.authorize(s, booking_reference, access_token, now=now_fn())
            return {"booking": _booking(appt, s, settings.tz, with_customer=True)}

    @mcp.tool(name="cancel_booking")
    def cancel_booking_tool(booking_reference: str, access_token: str) -> dict:
        """Cancel a booking. Call ONLY after the customer explicitly confirmed."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
            appt = verification.authorize(s, booking_reference, access_token, now=now_fn())
            cancel_booking(s, appt, now=now_fn())
            payload = {"booking": _booking(appt, s, settings.tz)}
        flush_outbox()
        return payload

    @mcp.tool(name="reschedule_booking")
    def reschedule_booking_tool(
        booking_reference: str,
        access_token: str,
        new_start_at: Annotated[str, Field(description="Exact start_at of a free slot from find_available_slots")],
        new_barber_id: int | None = None,
    ) -> dict:
        """Move an existing booking to another free slot in one step (no hold_slot, no
        confirm_booking). Call ONLY after the customer explicitly confirmed the new time."""
        with unit_of_work() as s:
            settings = load_booking_settings(s)
            appt = verification.authorize(s, booking_reference, access_token, now=now_fn())
            result = reschedule_booking(
                s, appt, _parse_datetime(new_start_at, settings.tz), new_barber_id, now=now_fn()
            )
            queue_booking_email(
                s, result.appointment, result.management_token, settings.tz, rescheduled=True
            )
            payload = {
                "booking": _booking(result.appointment, s, settings.tz, with_customer=True),
                "management_token": result.management_token,
                "manage_url": _manage_url(result.management_token),
                "note": "The old booking is cancelled. Tell the customer the NEW booking_reference.",
            }
        flush_outbox()
        return payload

    @mcp.tool(name="join_waitlist")
    def join_waitlist_tool(
        service_id: int,
        date_from: str,
        date_to: str,
        customer_name: str,
        email: str | None = None,
        phone: str | None = None,
        barber_id: int | None = None,
        not_before: str | None = None,
        not_after: str | None = None,
    ) -> dict:
        """Put the customer on the waiting list. Only when the customer asks for it or agrees
        to it after you offered; needs their name and email or phone."""
        with unit_of_work() as s:
            entry = waitlist.join_waitlist(
                s,
                service_id,
                _parse_date(date_from),
                _parse_date(date_to),
                customer_name,
                email,
                phone,
                barber_id,
                TimePreference(_parse_time(not_before), _parse_time(not_after)),
            )
            return {"waitlist_id": entry.id, "message": "Added to the waiting list."}

    return mcp


def _manage_url(token: str) -> str:
    return f"{get_settings().web_base_url.rstrip('/')}/booking/{token}"


def _hhmm(value: time | None) -> str | None:
    return value.strftime("%H:%M") if value else None


def _parse_date(value: str) -> date:
    try:
        return date.fromisoformat((value or "").strip())
    except ValueError:
        raise InvalidInput(f"Datum '{value}' nije u formatu YYYY-MM-DD") from None


def _parse_time(value: str | None) -> time | None:
    if value is None or not value.strip():
        return None
    try:
        return time.fromisoformat(value.strip())
    except ValueError:
        raise InvalidInput(f"Vreme '{value}' nije u formatu HH:MM") from None


def _parse_datetime(value: str, tz) -> datetime:
    """ISO datum-vreme; bez vremenske zone se tumači kao lokalno vreme salona."""
    try:
        parsed = datetime.fromisoformat((value or "").strip())
    except ValueError:
        raise InvalidInput(f"'{value}' nije u formatu YYYY-MM-DDTHH:MM") from None
    return parsed.replace(tzinfo=tz) if parsed.tzinfo is None else parsed.astimezone(UTC)


def _employee_names(session: Session, ids: set[int]) -> dict[int, str]:
    return {e.id: e.first_name for e in session.query(Employee).filter(Employee.id.in_(ids))}
