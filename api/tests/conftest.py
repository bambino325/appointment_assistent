from collections.abc import Iterator

import pytest
from sqlalchemy import Engine, create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.testdb import ensure_database, truncate_all


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """Test baza `<ime>_test` sa migriranom šemom. Pravi se ako ne postoji."""
    try:
        url = ensure_database("test")
    except OperationalError as exc:
        pytest.fail(
            "Postgres nije dostupan. Pokreni ga sa `docker compose up -d --wait` "
            f"(Docker Desktop mora raditi).\n{exc}",
            pytrace=False,
        )
    test_engine = create_engine(url)
    yield test_engine
    test_engine.dispose()


@pytest.fixture
def session_factory(engine: Engine) -> sessionmaker[Session]:
    """Čist skup tabela za svaki test (TRUNCATE, jer testovi konkurentnosti komituju)."""
    truncate_all(engine)
    return sessionmaker(bind=engine, expire_on_commit=False)


@pytest.fixture
def db(session_factory: sessionmaker[Session]) -> Iterator[Session]:
    with session_factory() as session:
        yield session
