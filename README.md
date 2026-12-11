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

# 2. Postgres 17 + Mailpit + Adminer
docker compose up -d --wait

# 3. API (sa reload-om); migracije i početni podaci pri prvom pokretanju
cd api
uv sync
uv run alembic upgrade head
uv run python -m app.seed
uv run uvicorn app.main:app --reload

# 4. Worker (u drugom terminalu): podsetnici i lista čekanja
cd api
uv run python -m app.worker

# 5. Web (opciono, u drugom terminalu)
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
| Adminer (pregled baze) | http://localhost:8080 (System `PostgreSQL`, Server `postgres`, ostalo iz `.env`) |

Zaustavljanje: `docker compose down` (podaci ostaju u volumenu; `docker compose down -v` ih briše).

Ceo sistem (API, worker i web) se opciono može pokrenuti i u kontejnerima:
`docker compose --profile app up --build`. API sam primeni migracije i seed. Ollama i dalje radi
nativno na računaru; kontejner joj pristupa na `host.docker.internal:11434`
(`DOCKER_LLM_BASE_URL` u `.env` menja tu adresu).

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

## Panel za osoblje (faza 4)

Panel je na http://localhost:3000/panel. Frizer vidi svoj raspored (dan i nedelja). Admin vidi sve
rasporede, otkazuje termine, označava nedolazak i upravlja uslugama, osobljem, radnim vremenom i odsustvima.

Nalozi nemaju podrazumevanu lozinku. Posle seed-a je postavi u terminalu (najmanje 8 karaktera):

```bash
cd api
uv run python -m app.admin.set_password                        # spisak naloga
uv run python -m app.admin.set_password owner@thecut.local     # admin
uv run python -m app.admin.set_password marko@thecut.local     # frizer
```

Isto važi za frizera dodatog iz panela. Van razvoja (`APP_ENV` različit od `development`) mora se
postaviti `PANEL_JWT_SECRET`.

## Worker (faza 5)

`uv run python -m app.worker` radi u petlji (`WORKER_INTERVAL_SECONDS`, podrazumevano 30 s), a
`--once` izvrši jedan krug. Ne koristi LLM.

- **Podsetnici** 24h i 2h pre termina, samo mušterijama sa emailom.
- **Lista čekanja:** kad se oslobodi termin, prvom po redu se čuva 20 minuta i stiže mu link
  `/waitlist/<token>`. Ko ne prihvati na vreme ispada sa liste. Ponude idu samo od 08 do 21h.
- **Istek hold-ova** i slanje mejlova iz outbox-a (neuspelo slanje se ponavlja posle 1 i 5 minuta).

Rokovi i sati su u tabeli `settings` (`reminder_early`, `reminder_late`, `waitlist_offer_ttl`,
`waitlist_offer_from`, `waitlist_offer_until`).

## AI agent (faza 2)

Agent je MCP klijent (`app/agent/`) koji razgovara sa lokalnim modelom i poziva alate MCP servera
(`app/mcp/`). Model radi preko OpenAI-kompatibilnog API-ja, pa se menja samo `LLM_*` u `.env`.

```bash
# Ollama (nativno na Windows-u), npr. model za 4 GB VRAM:
ollama pull qwen3.5:4b
# Preporuka: OLLAMA_CONTEXT_LENGTH=8192 (podrazumevanih 4096 je premalo uz 12 alata)

cd api
uv run python -m app.agent.cli                  # razgovor u terminalu (razvojna baza + seed)
uv run python -m app.mcp                        # MCP server (stdio) za Claude Code / MCP Inspector
uv run python -m app.mcp --http --port 8001     # ili streamable HTTP na /mcp
uv run python -m evals.run --model qwen3.5:4b   # eval skup (~20 scenarija), rezultati u evals/results/
uv run python -m evals.run --only book_combo,cancel_with_token --repeat 3
```

Evali koriste zasebnu bazu `<POSTGRES_DB>_eval` i zamrznut sat (nedelja 2026-12-06 18:00).
Verifikacioni kodovi (OTP) idu preko outbox-a na Mailpit (http://localhost:8025).

**GTX 1050 i CUDA:** ako Ollama javi `CUDA error: the provided PTX was compiled with an unsupported toolchain`,
upravljački program NVIDIA je prestar za Ollama. Ažuriraj ga (R580 je poslednja grana sa podrškom za Pascal)
ili privremeno pokreni Ollama bez GPU-a (`CUDA_VISIBLE_DEVICES=-1`, sporije).

## Konfiguracija

Sve se podešava preko `.env` u korenu repoa (vidi [.env.example](.env.example)). Isti fajl koriste
`docker-compose` i API. Promenljive okruženja imaju prednost nad `.env`.

## Struktura

```
api/    FastAPI aplikacija, tests/, Dockerfile
          app/models.py   ORM modeli (šema), alembic/ migracije, app/seed.py početni podaci
          app/core/       booking logika (dostupnost, hold, potvrda, otkazivanje, pomeranje, OTP, parser datuma,
                          poslovi osoblja, podsetnici, lista čekanja)
          app/worker/     pozadinski poslovi
          app/admin/      panel API (prijava, JWT, raspored, admin CRUD)
          app/mcp/        FastMCP server sa alatima za zakazivanje
          app/agent/      orchestrator (tool loop), LLM klijent, system prompt, CLI
          app/notifications.py  outbox (email preko SMTP-a/Mailpit)
          evals/          eval skup za poređenje modela
          app/routers/    HTTP rute
web/    Next.js (App Router): sajt sa chat widgetom, stranice /booking/[token], /waitlist/[token] i /panel
docker-compose.yml   postgres, mailpit (+ api pod profilom "api")
```
