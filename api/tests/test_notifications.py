import smtplib
from datetime import UTC, datetime, timedelta

import pytest

from app.models import Notification, NotificationStatus, NotifyVia
from app.notifications import send_pending


class FakeSMTP:
    sent: list = []
    fail = False

    def __init__(self, host, port, timeout=None):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def send_message(self, message):
        if FakeSMTP.fail:
            raise smtplib.SMTPException("down")
        FakeSMTP.sent.append(message)


@pytest.fixture(autouse=True)
def fake_smtp(monkeypatch):
    FakeSMTP.sent, FakeSMTP.fail = [], False
    monkeypatch.setattr(smtplib, "SMTP", FakeSMTP)


def add(db, channel=NotifyVia.email, recipient="pera@test.local"):
    item = Notification(recipient=recipient, channel=channel, template="otp",
                        payload={"code": "123456", "booking_reference": "TC-ABC234"})  # fmt: skip
    db.add(item)
    db.flush()
    return item


def test_sends_email_and_marks_sent(db):
    item = add(db)

    assert send_pending(db) == 1

    assert item.status == NotificationStatus.sent and item.sent_at is not None
    message = FakeSMTP.sent[0]
    assert message["To"] == "pera@test.local"
    assert "123456" in message.get_content() and "TC-ABC234" in message.get_content()


def test_skips_non_email_channels(db):
    item = add(db, NotifyVia.sms, "+381641234567")

    assert send_pending(db) == 0
    assert item.status == NotificationStatus.pending and FakeSMTP.sent == []


def test_failed_sends_are_retried_then_marked_failed(db):
    item = add(db)
    FakeSMTP.fail = True

    assert send_pending(db) == 0
    assert send_pending(db) == 0  # pauza pre ponovnog pokušaja
    assert item.attempts == 1

    later = datetime.now(UTC)
    for minutes in (2, 10):
        assert send_pending(db, now=later + timedelta(minutes=minutes)) == 0

    assert item.attempts == 3 and item.status == NotificationStatus.failed
    assert send_pending(db, now=later + timedelta(hours=1)) == 0  # više se ne pokušava
