from collections.abc import Iterator
from functools import lru_cache

from sqlalchemy import Engine, create_engine
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from app.config import get_settings


class Base(DeclarativeBase):
    """Zajednička osnova za ORM modele (modeli su u app/models.py)."""


@lru_cache
def get_engine() -> Engine:
    # Konekcija se otvara tek pri prvom upitu, pa import ne zahteva bazu.
    # connect_timeout: bez njega zahtev visi kad baza nije dostupna.
    return create_engine(
        get_settings().database_url,
        pool_pre_ping=True,
        connect_args={"connect_timeout": 3},
    )


@lru_cache
def get_session_factory() -> sessionmaker[Session]:
    return sessionmaker(bind=get_engine(), expire_on_commit=False)


def get_db() -> Iterator[Session]:
    """FastAPI dependency: jedna sesija po zahtevu."""
    with get_session_factory()() as session:
        yield session
