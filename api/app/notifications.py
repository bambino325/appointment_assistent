"""Outbox: slanje čekajućih obaveštenja (za sada samo email preko SMTP-a, lokalno Mailpit).

Worker iz faze 5 poziva `send_pending` periodično; do tada ga MCP sloj i rute pozivaju
odmah posle komita (best effort), da mejl stigne u Mailpit.
"""

import logging
import smtplib
from datetime import datetime, tzinfo
from email.message import EmailMessage

from sqlalchemy import func, select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import Appointment, Employee, Notification, NotificationStatus, NotifyVia, Service

log = logging.getLogger(__name__)
MAX_ATTEMPTS = 3


_WEEKDAYS_SR = ["ponedeljak", "utorak", "sreda", "četvrtak", "petak", "subota", "nedelja"]
_MONTHS_SR = [
    "januar", "februar", "mart", "april", "maj", "jun",
    "jul", "avgust", "septembar", "oktobar", "novembar", "decembar",
]  # fmt: skip


def format_when_sr(local: datetime) -> str:
    return (
        f"{_WEEKDAYS_SR[local.weekday()]}, {local.day}. {_MONTHS_SR[local.month - 1]} "
        f"{local.year}. u {local:%H:%M}"
    )


def queue_booking_email(
    session: Session, appt: Appointment, token: str, tz: tzinfo, rescheduled: bool = False
) -> Notification | None:
    """Stavlja potvrdu rezervacije (sa linkom za upravljanje) u outbox. Samo ako ima email.

    Token je u payload-u tek do slanja: `send_pending` ga briše čim mejl ode.
    """
    if not appt.customer_email:
        return None
    service = session.get(Service, appt.service_id)
    barber = session.get(Employee, appt.employee_id)
    local = appt.start_at.astimezone(tz)
    item = Notification(
        appointment_id=appt.id,
        recipient=appt.customer_email,
        channel=NotifyVia.email,
        template="booking_confirmed",
        payload={
            "booking_reference": appt.booking_reference,
            "customer_name": appt.customer_name,
            "service": service.name if service else "",
            "barber": barber.first_name if barber else "",
            "when_sr": format_when_sr(local),
            "when_en": _when_en(local),
            "price_eur": float(appt.price_snapshot),
            "rescheduled": rescheduled,
            "manage_url": f"{get_settings().web_base_url.rstrip('/')}/booking/{token}",
        },
    )
    session.add(item)
    session.flush()
    return item


def queue_barber_email(
    session: Session, appt: Appointment, tz: tzinfo, moved_to: Appointment | None = None
) -> Notification:
    """Frizeru javlja da je termin otkazan, odnosno pomeren (`moved_to` je novi termin).

    Kod promene frizera mejl dobija samo stari; novom je to nova rezervacija (vidi je u panelu).
    """
    barber = session.get(Employee, appt.employee_id)
    assert barber is not None  # FK
    payload = _staff_payload(session, appt, tz)
    if moved_to is not None:
        local = moved_to.start_at.astimezone(tz)
        new_barber = session.get(Employee, moved_to.employee_id)
        payload |= {
            "new_when_sr": format_when_sr(local),
            "new_when_en": _when_en(local),
            "new_barber": new_barber.first_name if new_barber else "",
        }
    item = Notification(
        appointment_id=appt.id,
        recipient=barber.email,
        channel=NotifyVia.email,
        template="barber_moved" if moved_to is not None else "barber_cancelled",
        payload=payload,
    )
    session.add(item)
    session.flush()
    return item


def queue_cancellation_email(
    session: Session, appt: Appointment, tz: tzinfo
) -> Notification | None:
    """Mušteriji javlja da je salon otkazao termin. Samo ako ima email."""
    if not appt.customer_email:
        return None
    item = Notification(
        appointment_id=appt.id,
        recipient=appt.customer_email,
        channel=NotifyVia.email,
        template="cancelled_by_salon",
        payload=_staff_payload(session, appt, tz) | {"site_url": get_settings().web_base_url},
    )
    session.add(item)
    session.flush()
    return item


def _when_en(local: datetime) -> str:
    return f"{local:%A, %d %B %Y} at {local:%H:%M}"


def _staff_payload(session: Session, appt: Appointment, tz: tzinfo) -> dict:
    service = session.get(Service, appt.service_id)
    barber = session.get(Employee, appt.employee_id)
    local = appt.start_at.astimezone(tz)
    return {
        "booking_reference": appt.booking_reference,
        "customer_name": appt.customer_name,
        "customer_phone": appt.customer_phone,
        "service": service.name if service else "",
        "barber": barber.first_name if barber else "",
        "when_sr": format_when_sr(local),
        "when_en": _when_en(local),
    }


def render(notification: Notification) -> tuple[str, str]:
    payload = notification.payload or {}
    if notification.template == "booking_confirmed":
        return _render_booking(payload)
    if notification.template in ("barber_cancelled", "barber_moved"):
        return _render_barber(payload, moved=notification.template == "barber_moved")
    if notification.template == "cancelled_by_salon":
        return _render_cancelled_by_salon(payload)
    if notification.template == "otp":
        return (
            "The Cut - verifikacioni kod / verification code",
            f"Vaš kod za upravljanje rezervacijom {payload.get('booking_reference', '')} je "
            f"{payload['code']}. Važi 10 minuta.\n\n"
            f"Your code to manage booking {payload.get('booking_reference', '')} is "
            f"{payload['code']}. It is valid for 10 minutes.",
        )
    raise ValueError(f"Nepoznat šablon: {notification.template}")


def _render_booking(p: dict) -> tuple[str, str]:
    moved = p.get("rescheduled")
    subject = (
        "The Cut - termin je pomeren / booking moved"
        if moved
        else "The Cut - potvrda termina / booking confirmed"
    )
    body = (
        f"Zdravo {p['customer_name']},\n\n"
        f"{'Vaš termin je pomeren.' if moved else 'Vaš termin je potvrđen.'}\n"
        f"Usluga: {p['service']}\nFrizer: {p['barber']}\nTermin: {p['when_sr']}\n"
        f"Cena: {p['price_eur']:.0f} EUR\nReferenca: {p['booking_reference']}\n\n"
        f"Otkazivanje ili pomeranje termina: {p['manage_url']}\n"
        "Link je lična tajna, nemojte ga deliti.\n\n"
        "-----\n\n"
        f"Hi {p['customer_name']},\n\n"
        f"{'Your booking has been moved.' if moved else 'Your booking is confirmed.'}\n"
        f"Service: {p['service']}\nBarber: {p['barber']}\nWhen: {p['when_en']}\n"
        f"Price: {p['price_eur']:.0f} EUR\nReference: {p['booking_reference']}\n\n"
        f"Cancel or move your booking: {p['manage_url']}\n"
        "Keep this link private."
    )
    return subject, body


def _render_barber(p: dict, moved: bool) -> tuple[str, str]:
    subject = (
        "The Cut - pomeren termin / booking moved"
        if moved
        else "The Cut - otkazan termin / booking cancelled"
    )
    phone = p.get("customer_phone")
    customer = f"{p['customer_name']}{f' ({phone})' if phone else ''}"
    new_sr = f"Novi termin: {p['new_when_sr']}, frizer {p['new_barber']}\n" if moved else ""
    new_en = f"New time: {p['new_when_en']}, barber {p['new_barber']}\n" if moved else ""
    body = (
        f"Zdravo {p['barber']},\n\n"
        f"{'Termin je pomeren.' if moved else 'Termin je otkazan.'}\n"
        f"Mušterija: {customer}\nUsluga: {p['service']}\n"
        f"{'Stari termin' if moved else 'Termin'}: {p['when_sr']}\n{new_sr}"
        f"Referenca: {p['booking_reference']}\n\n"
        "-----\n\n"
        f"Hi {p['barber']},\n\n"
        f"{'A booking has been moved.' if moved else 'A booking has been cancelled.'}\n"
        f"Customer: {customer}\nService: {p['service']}\n"
        f"{'Old time' if moved else 'When'}: {p['when_en']}\n{new_en}"
        f"Reference: {p['booking_reference']}"
    )
    return subject, body


def _render_cancelled_by_salon(p: dict) -> tuple[str, str]:
    body = (
        f"Zdravo {p['customer_name']},\n\n"
        "Nažalost, salon je morao da otkaže vaš termin.\n"
        f"Usluga: {p['service']}\nFrizer: {p['barber']}\nTermin: {p['when_sr']}\n"
        f"Referenca: {p['booking_reference']}\n\n"
        f"Novi termin možete zakazati na {p['site_url']}\n\n"
        "-----\n\n"
        f"Hi {p['customer_name']},\n\n"
        "Unfortunately the salon had to cancel your booking.\n"
        f"Service: {p['service']}\nBarber: {p['barber']}\nWhen: {p['when_en']}\n"
        f"Reference: {p['booking_reference']}\n\n"
        f"You can book a new time at {p['site_url']}"
    )
    return "The Cut - otkazan termin / booking cancelled", body


def _scrub(item: Notification) -> None:
    """Posle slanja link (bearer token) više ne treba da stoji u bazi."""
    if item.payload and "manage_url" in item.payload:
        item.payload = {k: v for k, v in item.payload.items() if k != "manage_url"}


def send_pending(session: Session, now: datetime | None = None) -> int:
    """Šalje email obaveštenja koja čekaju. Vraća broj poslatih. Ne komituje."""
    settings = get_settings()
    # Bez eksplicitnog `now` poredi se u satu baze (isti sat koji je upisao `send_after`),
    # da razlika između sata aplikacije i baze ne zadrži tek upisano obaveštenje.
    due = now if now is not None else func.now()
    sent_at = now if now is not None else datetime.now().astimezone()
    pending = session.scalars(
        select(Notification)
        .where(
            Notification.status == NotificationStatus.pending,
            Notification.channel == NotifyVia.email,
            Notification.send_after <= due,
        )
        .order_by(Notification.id)
        .with_for_update(skip_locked=True)
    ).all()
    sent = 0
    for item in pending:
        try:
            subject, body = render(item)
            message = EmailMessage()
            message["From"], message["To"], message["Subject"] = (
                settings.mail_from,
                item.recipient,
                subject,
            )
            message.set_content(body)
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=5) as smtp:
                smtp.send_message(message)
        except Exception:  # noqa: BLE001 - jedno neuspelo slanje ne sme da zaustavi ostala
            log.exception("Slanje obaveštenja %s nije uspelo", item.id)
            item.attempts += 1
            if item.attempts >= MAX_ATTEMPTS:
                item.status = NotificationStatus.failed
                _scrub(item)
            continue
        item.status = NotificationStatus.sent
        item.sent_at = sent_at
        _scrub(item)
        sent += 1
    session.flush()
    return sent


def deliver_outbox(factory: sessionmaker[Session]) -> None:
    """Best effort slanje odmah posle komita; greška ne sme da obori zahtev."""
    try:
        with factory() as session:
            send_pending(session)
            session.commit()
    except Exception:  # noqa: BLE001
        log.exception("Slanje obaveštenja nije uspelo")
