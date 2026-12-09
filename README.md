# The Cut - AI asistent za zakazivanje termina

Monorepo: `/api` (FastAPI, Python 3.12, uv) i `/web` (Next.js). Plan projekta je u [Project_plan.MD](Project_plan.MD).

## Preduslovi

- [Docker Desktop](https://www.docker.com/products/docker-desktop/) (mora biti pokrenut)
- [uv](https://docs.astral.sh/uv/) (instalira i Python 3.12 po potrebi)
- Node.js 22+ (samo za `/web`)

## Pokretanje razvojnog okruženja

```bash
# 1. Konfiguracija (jednom)
cp .env.example .env

# 2. Postgres 17 + Mailpit
docker compose up -d --wait

# 3. API (sa reload-om); migracije i početni podaci pri prvom pokretanju
cd api
uv sync
uv run alembic upgrade head
uv run python -m app.seed
uv run uvicorn app.main:app --reload

# 4. Web (opciono, u drugom terminalu)
cd web
npm install
npm run dev
```

| Servis | Adresa |
|---|---|
| API | http://localhost:8000 (docs: `/docs`) |
| Health (liveness) | http://localhost:8000/health |
| Health (baza) | http://localhost:8000/health/db (503 ako baza nije dostupna) |
| Web | http://localhost:3000 |
| Mailpit UI | http://localhost:8025 (SMTP na `localhost:1025`) |
| Postgres | `localhost:5432` (korisnik/lozinka/baza iz `.env`) |

Zaustavljanje: `docker compose down` (podaci ostaju u volumenu; `docker compose down -v` ih briše).

API se opciono može pokrenuti i u kontejneru: `docker compose --profile api up --build`.

## Baza i testovi

```bash
cd api
uv run alembic upgrade head                           # primeni migracije
uv run alembic revision --autogenerate -m "opis"      # nova migracija (pregledaj je pre commita)
uv run python -m app.seed                             # usluge, frizeri, radno vreme (idempotentno)
uv run pytest                                         # svi testovi
```

Testovi baze zahtevaju pokrenut Postgres (`docker compose up -d --wait`). Koriste zasebnu bazu
`<POSTGRES_DB>_test` koju sami naprave i migriraju, pa razvojni podaci ostaju netaknuti.
Ako baza nije dostupna, testovi padaju sa porukom (ne preskaču se).

## Konfiguracija

Sve se podešava preko `.env` u korenu repoa (vidi [.env.example](.env.example)). Isti fajl koriste
`docker-compose` i API. Promenljive okruženja imaju prednost nad `.env`.

## Struktura

```
api/    FastAPI aplikacija, tests/, Dockerfile
          app/models.py   ORM modeli (šema), alembic/ migracije, app/seed.py početni podaci
          app/core/       booking logika (dostupnost, hold, potvrda, otkazivanje, pomeranje)
          app/routers/    HTTP rute
web/    Next.js (App Router) kostur
docker-compose.yml   postgres, mailpit (+ api pod profilom "api")
```
