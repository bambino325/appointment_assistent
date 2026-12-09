"""OTP provera kontakta i kratkotrajni "grant" za upravljanje rezervacijom.

Mušterija bez linka (management tokena) dokazuje da je vlasnik rezervacije kodom koji
stiže na email/telefon sa rezervacije. Posle toga dobija grant koji važi kratko.
Autorizaciju sprovodi backend; model samo prosleđuje vrednosti koje mu mušterija da.
"""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.availability import require_aware, utc_now
from app.core.booking import authorize_by_token, normalize_phone
from app.core.errors import InvalidInput, NotAuthorized
from app.models import (
    Appointment,
    AppointmentStatus,
    Notification,
    NotifyVia,
    VerificationCode,
)

PURPOSE = "manage_booking"
CODE_TTL = timedelta(minutes=10)
GRANT_TTL = timedelta(minutes=15)
MAX_ATTEMPTS = 5
MAX_CODES_PER_WINDOW = 3  # najviše tri koda po rezervaciji u 15 minuta (zaštita od spamovanja)
CODE_WINDOW = timedelta(minutes=15)
GRANT_PREFIX = "g1"


def _sign(message: str) -> str:
    key = get_settings().grant_secret.encode()
    return hmac.new(key, message.encode(), hashlib.sha256).hexdigest()


def _normalize_contact(contact: str) -> tuple[str, NotifyVia]:
    contact = (contact or "").strip()
    if "@" in contact:
        return contact.lower(), NotifyVia.email
    phone = normalize_phone(contact)
    if phone is None:
        raise InvalidInput("Potreban je email ili telefon sa rezervacije")
    return phone, NotifyVia.sms


def _find_confirmed(session: Session, booking_reference: str) -> Appointment | None:
    return session.scalar(
        select(Appointment).where(
            Appointment.booking_reference == (booking_reference or "").strip().upper(),
            Appointment.status == AppointmentStatus.confirmed,
        )
    )


def _contact_matches(appt: Appointment, contact: str) -> bool:
    on_file = (appt.customer_email or "").lower(), appt.customer_phone or ""
    return contact in on_file and contact != ""


def request_verification(
    session: Session, booking_reference: str, contact: str, now: datetime | None = None
) -> None:
    """Šalje kod ako se kontakt poklapa sa rezervacijom.

    Namerno ne vraća ništa i ne javlja da li rezervacija postoji, da se ne bi
    otkrivalo ko je zakazao.
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    contact, channel = _normalize_contact(contact)
    appt = _find_confirmed(session, booking_reference)
    if appt is None or not _contact_matches(appt, contact):
        return
    # Tiho ignorišemo prekoračenje: odgovor je isti, pa se ne otkriva da rezervacija postoji.
    # Sat baze, isti kao pri upisu `send_after`.
    recent = session.scalar(
        select(func.count())
        .select_from(Notification)
        .where(
            Notification.appointment_id == appt.id,
            Notification.template == "otp",
            Notification.send_after > func.now() - CODE_WINDOW,
        )
    )
    if (recent or 0) >= MAX_CODES_PER_WINDOW:
        return

    session.execute(
        delete(VerificationCode).where(
            VerificationCode.appointment_id == appt.id, VerificationCode.purpose == PURPOSE
        )
    )
    code = f"{secrets.randbelow(10**6):06d}"
    session.add(
        VerificationCode(
            contact=contact,
            code_hash=_code_hash(appt.booking_reference, contact, code),
            purpose=PURPOSE,
            appointment_id=appt.id,
            expires_at=now + CODE_TTL,
        )
    )
    session.add(
        Notification(
            appointment_id=appt.id,
            recipient=contact,
            channel=channel,
            template="otp",
            payload={"code": code, "booking_reference": appt.booking_reference},
        )
    )
    session.flush()


def verify_code(
    session: Session,
    booking_reference: str,
    contact: str,
    code: str,
    now: datetime | None = None,
) -> str | None:
    """Vraća grant ako je kod ispravan, inače None.

    Ne baca izuzetak za pogrešan kod: pozivalac mora da komituje da bi se
    brojač pokušaja sačuvao (inače bi rollback omogućio pogađanje koda).
    """
    now = require_aware(now, "now") if now is not None else utc_now()
    contact, _ = _normalize_contact(contact)
    appt = _find_confirmed(session, booking_reference)
    if appt is None:
        return None
    row = session.scalar(
        select(VerificationCode)
        .where(
            VerificationCode.appointment_id == appt.id,
            VerificationCode.purpose == PURPOSE,
            VerificationCode.contact == contact,
            VerificationCode.expires_at > now,
        )
        .order_by(VerificationCode.id.desc())
        .with_for_update()
    )
    if row is None or row.attempts >= MAX_ATTEMPTS:
        return None
    row.attempts += 1
    expected = _code_hash(appt.booking_reference, contact, (code or "").strip())
    if not hmac.compare_digest(expected, row.code_hash):
        session.flush()
        return None
    session.delete(row)  # kod je jednokratan
    session.flush()
    return _make_grant(appt, now + GRANT_TTL)


def authorize(
    session: Session, booking_reference: str, access_token: str, now: datetime | None = None
) -> Appointment:
    """Termin za referencu ako je `access_token` ispravan management token ili grant."""
    now = require_aware(now, "now") if now is not None else utc_now()
    token = (access_token or "").strip()
    if token.startswith(GRANT_PREFIX + "."):
        return _authorize_grant(session, booking_reference, token, now)
    return authorize_by_token(session, booking_reference, token)


def _code_hash(reference: str, contact: str, code: str) -> str:
    return _sign(f"otp:{reference}:{contact}:{code}")


def _make_grant(appt: Appointment, expires: datetime) -> str:
    payload = f"{appt.id}.{int(expires.timestamp())}"
    return f"{GRANT_PREFIX}.{payload}.{_sign('grant:' + payload)}"


def _authorize_grant(session: Session, reference: str, grant: str, now: datetime) -> Appointment:
    try:
        _, appt_id, expires, signature = grant.split(".")
        payload = f"{appt_id}.{expires}"
        valid = hmac.compare_digest(signature, _sign("grant:" + payload))
        valid = valid and int(expires) > now.timestamp()
    except ValueError:
        valid = False
    appt = session.get(Appointment, int(appt_id)) if valid else None
    if appt is None or appt.booking_reference != (reference or "").strip().upper():
        raise NotAuthorized("Neispravna referenca ili token")
    return appt
