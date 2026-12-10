"""Postavljanje lozinke za panel: `uv run python -m app.admin.set_password <email>`."""

import getpass
import sys

from sqlalchemy import func, select

from app.admin.auth import hash_password
from app.core.errors import BookingError
from app.db import get_session_factory
from app.models import Employee


def main(argv: list[str]) -> int:
    with get_session_factory()() as session:
        if len(argv) != 1:
            print("Upotreba: python -m app.admin.set_password <email>\n\nNalozi:")
            for e in session.scalars(select(Employee).order_by(Employee.id)):
                state = "ima lozinku" if e.password_hash else "bez lozinke"
                print(f"  {e.email}  ({e.role.value}, {state})")
            return 2
        employee = session.scalar(
            select(Employee).where(func.lower(Employee.email) == argv[0].strip().lower())
        )
        if employee is None:
            print(f"Nalog {argv[0]} ne postoji.")
            return 1
        password = getpass.getpass("Nova lozinka: ")
        if password != getpass.getpass("Ponovite lozinku: "):
            print("Lozinke se ne poklapaju.")
            return 1
        try:
            employee.password_hash = hash_password(password)
        except BookingError as exc:
            print(exc.message)
            return 1
        session.commit()
    print("Lozinka je postavljena.")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
