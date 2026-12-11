"""Podsetnici pred termin (rokovi `reminder_early` i `reminder_late` iz `settings`).

Ne zakazuju se unapred pri potvrdi, nego worker periodično traži termine koji su ušli u rok.
Tako otkazivanje i pomeranje ne moraju ništa da čiste.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.availability import require_aware, utc_now
from app.core.settings_store import load_booking_settings
from app.models import Appointment, AppointmentStatus, Notification
from app.notifications import queue_reminder


def queue_due_reminders(session: Session, now: datetime | None = None) -> int:
    """Stavlja dospele podsetnike u outbox, svaki najviše jednom po terminu. Vraća broj.

    Ko je zakazao unutar roka ne dobija taj podsetnik (upravo je dobio potvrdu). Ako je worker
    stajao pa su oba roka prošla, šalje se samo kasniji.
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    settings = load_booking_settings(session)
    early, late = settings.reminder_early_delta, settings.reminder_late_delta
    # Zaključavanje: dva workera ne smeju da pošalju isti podsetnik.
    appointments = session.scalars(
        select(Appointment)
        .where(
            Appointment.status == AppointmentStatus.confirmed,
            Appointment.customer_email.is_not(None),
            Appointment.start_at > now,
            Appointment.start_at <= now + max(early, late),
        )
        .order_by(Appointment.start_at)
        .with_for_update(skip_locked=True)
    ).all()

    queued = 0
    for appt in appointments:
        template, lead = (
            ("reminder_late", late) if appt.start_at - now <= late else ("reminder_early", early)
        )
        if appt.created_at > appt.start_at - lead:
            continue
        already = session.scalar(
            select(Notification.id)
            .where(Notification.appointment_id == appt.id, Notification.template == template)
            .limit(1)
        )
        if already is not None:
            continue
        queue_reminder(session, appt, template, settings.tz, now, settings.cancel_cutoff)
        queued += 1
    return queued
