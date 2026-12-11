"""Podešavanja booking pravila iz tabele `settings` (sa podrazumevanim vrednostima)."""

from datetime import timedelta
from zoneinfo import ZoneInfo

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Setting


class BookingSettings(BaseModel):
    """Ključevi odgovaraju redovima u `settings`. Jedinice su u imenu polja ili komentaru."""

    timezone: str = "Europe/Belgrade"
    slot_step: int = 15  # minuta
    buffer: int = 10  # minuta posle svakog termina
    min_notice: int = 60  # minuta unapred
    max_advance: int = 30  # dana unapred
    cancel_cutoff: int = 120  # minuta pre termina
    hold_ttl: int = 5  # minuta
    waitlist_offer_ttl: int = 20  # minuta
    waitlist_offer_from: int = 8  # sat (lokalni) od kog se šalju ponude
    waitlist_offer_until: int = 21  # sat od kog se više ne šalju
    reminder_early: int = 1440  # minuta pre termina (prvi podsetnik)
    reminder_late: int = 120  # minuta pre termina (drugi podsetnik)

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def buffer_delta(self) -> timedelta:
        return timedelta(minutes=self.buffer)

    @property
    def min_notice_delta(self) -> timedelta:
        return timedelta(minutes=self.min_notice)

    @property
    def max_advance_delta(self) -> timedelta:
        return timedelta(days=self.max_advance)

    @property
    def cancel_cutoff_delta(self) -> timedelta:
        return timedelta(minutes=self.cancel_cutoff)

    @property
    def hold_ttl_delta(self) -> timedelta:
        return timedelta(minutes=self.hold_ttl)

    @property
    def waitlist_offer_ttl_delta(self) -> timedelta:
        return timedelta(minutes=self.waitlist_offer_ttl)

    @property
    def reminder_early_delta(self) -> timedelta:
        return timedelta(minutes=self.reminder_early)

    @property
    def reminder_late_delta(self) -> timedelta:
        return timedelta(minutes=self.reminder_late)


def load_booking_settings(session: Session) -> BookingSettings:
    rows = session.execute(select(Setting.key, Setting.value)).all()
    known = BookingSettings.model_fields.keys()
    return BookingSettings(**{key: value for key, value in rows if key in known})
