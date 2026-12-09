"""Pomoćne funkcije za zasebne baze (`<ime>_test`, `<ime>_eval`) koje dele testovi i evali."""

from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.engine import make_url

from app.config import get_settings
from app.db import Base

API_DIR = Path(__file__).resolve().parents[1]


def ensure_database(suffix: str) -> str:
    """Pravi bazu `<ime>_<suffix>` ako ne postoji i primenjuje migracije. Vraća njen URL.

    Baca sqlalchemy.exc.OperationalError ako Postgres nije dostupan.
    """
    url = make_url(get_settings().database_url)
    url = url.set(database=f"{url.database}_{suffix}")
    admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as conn:
            exists = conn.scalar(
                text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}
            )
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{url.database}"'))
    finally:
        admin.dispose()

    rendered = url.render_as_string(hide_password=False)
    config = Config(str(API_DIR / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", rendered.replace("%", "%%"))
    command.upgrade(config, "head")
    return rendered


def truncate_all(engine: Engine) -> None:
    tables = ", ".join(f'"{t.name}"' for t in Base.metadata.sorted_tables)
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))
