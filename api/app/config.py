from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Jedan .env u korenu monorepoa deli docker-compose i API.
# U Docker kontejneru fajl ne postoji i vrednosti dolaze iz okruženja.
ROOT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


DEV_PANEL_JWT_SECRET = "dev-only-change-me-panel-jwt-secret"  # van razvoja se odbija


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT_ENV_FILE, extra="ignore")

    app_env: str = "development"
    database_url: str = (
        "postgresql+psycopg://appointments:appointments@localhost:5432/appointments"
    )

    # Potpisivanje kratkotrajnih "grant" tokena posle OTP provere. U produkciji obavezno promeniti.
    grant_secret: str = "dev-only-change-me"

    # Prijava u panel: tajna za potpisivanje JWT-a (najmanje 32 karaktera) i trajanje sesije.
    panel_jwt_secret: str = DEV_PANEL_JWT_SECRET
    panel_token_hours: int = 8
    panel_login_per_minute: int = 5

    # Javni URL sajta: koristi se za management linkove u mejlovima i CORS.
    web_base_url: str = "http://localhost:3000"
    # Ograničenje učestalosti poruka u web chatu (po IP adresi i po sesiji).
    chat_rate_per_minute: int = 12

    # Razmak između dva kruga workera (podsetnici, lista čekanja, outbox).
    worker_interval_seconds: int = 30

    # SMTP za outbox (lokalno Mailpit).
    smtp_host: str = "localhost"
    smtp_port: int = 1025
    mail_from: str = "The Cut <no-reply@thecut.local>"

    # LLM: bilo koji OpenAI-kompatibilan API (lokalno Ollama).
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3.5:4b"
    llm_api_key: str = "ollama"  # Ollama ga ignoriše, ali klijent traži vrednost
    llm_temperature: float = 0.2
    llm_reasoning_effort: str = "none"  # "none" gasi "thinking" kod modela koji ga podržavaju; prazno = ne šalji
    llm_timeout_seconds: float = 180.0


@lru_cache
def get_settings() -> Settings:
    return Settings()
