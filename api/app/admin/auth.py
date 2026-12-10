"""Prijava osoblja: bcrypt za lozinke, JWT za sesiju.

Token nosi samo identitet. Uloga i status naloga čitaju se iz baze pri svakom zahtevu, a
promena lozinke poništava ranije izdate tokene (`pwv`).
"""

import hashlib
from datetime import datetime, timedelta

import bcrypt
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import DEV_PANEL_JWT_SECRET, get_settings
from app.core.availability import utc_now
from app.core.errors import InvalidInput
from app.db import get_db
from app.models import Employee, Role

ALGORITHM = "HS256"
MIN_PASSWORD_CHARS = 8
MAX_PASSWORD_BYTES = 72  # ograničenje bcrypt-a

_bearer = HTTPBearer(auto_error=False)
# Heš za nepostojeći nalog, da prijava traje isto bez obzira na to da li email postoji.
_DUMMY_HASH = bcrypt.hashpw(b"nepostojeci-nalog", bcrypt.gensalt()).decode()


def hash_password(password: str) -> str:
    if len(password) < MIN_PASSWORD_CHARS:
        raise InvalidInput(f"Lozinka mora imati najmanje {MIN_PASSWORD_CHARS} karaktera")
    if len(password.encode()) > MAX_PASSWORD_BYTES:
        raise InvalidInput(f"Lozinka sme imati najviše {MAX_PASSWORD_BYTES} bajta")
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def authenticate(db: Session, email: str, password: str) -> Employee | None:
    employee = db.scalar(
        select(Employee).where(func.lower(Employee.email) == email.strip().lower())
    )
    stored = employee.password_hash if employee is not None else None
    secret = password.encode()
    if len(secret) > MAX_PASSWORD_BYTES:
        return None
    matches = bcrypt.checkpw(secret, (stored or _DUMMY_HASH).encode())
    if employee is None or stored is None or not matches or not employee.active:
        return None
    return employee


def create_token(employee: Employee, now: datetime | None = None) -> str:
    now = now or utc_now()
    return jwt.encode(
        {
            "sub": str(employee.id),
            "pwv": _password_version(employee),
            "iat": now,
            "exp": now + timedelta(hours=get_settings().panel_token_hours),
        },
        _secret(),
        algorithm=ALGORITHM,
    )


def current_employee(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer),
    db: Session = Depends(get_db),
) -> Employee:
    unauthorized = HTTPException(401, "Prijavite se ponovo.", {"WWW-Authenticate": "Bearer"})
    if credentials is None:
        raise unauthorized
    try:
        claims = jwt.decode(
            credentials.credentials,
            _secret(),
            algorithms=[ALGORITHM],
            options={"require": ["sub", "exp"]},
        )
        employee_id = int(claims["sub"])
    except (jwt.InvalidTokenError, ValueError):
        raise unauthorized from None
    employee = db.get(Employee, employee_id)
    if (
        employee is None
        or not employee.active
        or claims.get("pwv") != _password_version(employee)
    ):
        raise unauthorized
    return employee


def require_admin(employee: Employee = Depends(current_employee)) -> Employee:
    if employee.role != Role.admin:
        raise HTTPException(403, "Ovu radnju može da uradi samo administrator.")
    return employee


def _password_version(employee: Employee) -> str:
    return hashlib.sha256((employee.password_hash or "").encode()).hexdigest()[:16]


def _secret() -> str:
    settings = get_settings()
    secret = settings.panel_jwt_secret
    if settings.app_env != "development" and (secret == DEV_PANEL_JWT_SECRET or len(secret) < 32):
        raise RuntimeError("Postavi PANEL_JWT_SECRET (najmanje 32 karaktera)")
    return secret
