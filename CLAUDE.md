# The Cut - AI asistent za zakazivanje termina

Monorepo: `/api` (FastAPI, Python 3.12, uv) i `/web` (Next.js).
Arhitektura, šema baze, odluke i faze su u `Project_plan.MD`. Pročitaj ga pre većih izmena i ne dupliraj ga ovde.
Postavljanje okruženja je u `README.md`.

## Komande
- Infrastruktura (Postgres 17 + Mailpit): `docker compose up -d --wait`
- API: `cd api && uv run uvicorn app.main:app --reload`
- Worker (podsetnici, lista čekanja, outbox): `cd api && uv run python -m app.worker` (`--once` za jedan krug)
- Testovi: `cd api && uv run pytest` (jedan test: `uv run pytest tests/test_x.py::test_y`)
- Zavisnosti: `uv add <paket>` (ne `pip install`; dev paketi: `uv add --dev`)
- Web: `cd web && npm run dev`
- Migracije: `uv run alembic upgrade head`, nova: `uv run alembic revision --autogenerate -m "..."` (EXCLUDE constraint i extension se pišu ručno, autogenerate ih ne hvata pouzdano)
- Agent u terminalu: `uv run python -m app.agent.cli` (traži Ollama sa modelom iz `LLM_MODEL`); MCP server: `uv run python -m app.mcp`
- Eval modela: `uv run python -m evals.run --model <ime>` (spor na CPU-u, filtriraj sa `--only`)
- Početni podaci: `uv run python -m app.seed` (idempotentno)
- Lozinka za panel: `uv run python -m app.admin.set_password <email>` (interaktivno)
- Testovi baze traže pokrenut Postgres (`docker compose up -d --wait`); koriste bazu `<ime>_test`

## Pravila za booking logiku (najvažnije)
- AI model ne računa ništa. Dostupnost, trajanje, cene i preklapanja računa samo `app/core` (čist Python, bez LLM-a i bez HTTP-a).
- Zaštita od duplih rezervacija je EXCLUDE constraint u bazi (`btree_gist`). Ne zamenjuj je proverom u kodu.
- Vreme je uvek `timestamptz` u bazi. Radno vreme se tumači u `Europe/Belgrade` preko `zoneinfo`. Nikad naivni `datetime`.
- Autorizaciju (management token / OTP) sprovodi backend, ne prompt. Agent nikad ne vidi tuđe rezervacije.
- Pravila (min notice, max advance, cutoff, buffer, TTL) idu u `settings` tabelu, ne u kod.
- Svaki MCP alat validira argumente Pydantic-om i vraća jasne greške modelu (`[kod] poruka`).
- Potvrdu mušterije sprovodi orchestrator, ne prompt: `confirm_booking` traži `hold_slot`, a `cancel/reschedule_booking` traže `get_booking` u PRETHODNOM krugu razgovora (`REQUIRES_EARLIER_TURN`).
- Pre izmene `app/agent/prompt.py` ili opisa alata pokreni eval (`evals/`): male izmene teksta pomeraju ponašanje malog modela.
- Nova logika u `app/core` ne ide bez pytest testa (granice radnog vremena, buffer, DST, konkurentnost).

## Konvencije
- Python: type hints svuda, Pydantic modeli za ulaz/izlaz, SQLAlchemy 2.x stil, sinhroni psycopg 3 drajver (`postgresql+psycopg://`).
- Konfiguracija samo kroz `app/config.py` (pydantic-settings) i `.env`. Nikad `os.environ` razbacan po kodu.
- Struktura `api/app`: `core`, `mcp`, `agent`, `channels`, `admin`, `worker`, `routers` (postoje sve).
- `app/core` ne komituje, to radi pozivalac. Svaka funkcija prima `now` radi testova; vreme uvek aware (UTC u bazi).
- LLM je lokalni Ollama preko OpenAI-kompatibilnog API-ja (`LLM_BASE_URL`, `LLM_MODEL`). Ne uvoditi SDK vezan za jednog provajdera.
- Jezik: komentari i commit poruke na srpskom (latinica), imena u kodu na engleskom. Korisnički tekstovi: srpski latinica + engleski.
- "uv" nije na PATH-u. Ako se poziva koristi "python -m uv"

## Granice (pitaj pre nego što uradiš)
- Ne menjati `.env` i ne komitovati tajne. Menja se samo `.env.example`.
- Ne dirati `api/.venv`, `web/.next`, `web/node_modules`.
- `docker compose down -v` briše bazu. Ne pokretati bez pitanja.
- Ne dodavati plaćene servise ni nove velike zavisnosti bez dogovora.
- Ne menjati odluke iz tabele "Donete odluke" u `Project_plan.MD` bez pitanja.

## Web (`/web`)
Next.js App Router. Pre pisanja koda pročitaj `web/AGENTS.md` (verzija Next.js može imati izmene u odnosu na ono što znaš).
Izgled sajta prati mockup `web/the_cut_homepage.html`.

## Radni tok
- Radi fazu po fazu iz `Project_plan.MD`. Ne preskači unapred.
- Posle izmene pokreni testove pre nego što kažeš da je gotovo.
- Za netrivijalne izmene prvo predloži plan.
