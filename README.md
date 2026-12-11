# The Cut

**AI asistent za zakazivanje termina kod frizera.** Mušterija razgovara sa asistentom na sajtu (srpski ili engleski), a asistent pronalazi slobodan termin i rezerviše ga. Model radi lokalno (Ollama), bez plaćenih servisa.

## Šta može

- **Chat na sajtu** sa karticama termina i dugmetom „Potvrdi“, odgovor stiže postepeno (streaming)
- **Zakazivanje, otkazivanje i pomeranje** termina kod izabranog ili bilo kog slobodnog frizera
- **Lista čekanja:** kad se oslobodi termin, prvi na listi dobija ponudu mejlom
- **Mejlovi:** potvrda sa linkom za upravljanje rezervacijom, podsetnici 24h i 2h pre termina, obaveštenje frizeru o otkazivanju
- **Panel za osoblje:** frizer vidi svoj raspored, admin upravlja uslugama, frizerima, radnim vremenom i odsustvima
- **Bez naloga za mušterije:** kontakt je email, a rezervacijom se upravlja preko linka ili jednokratnog koda (OTP)

## Najvažnije odluke

- **AI ne računa ništa.** Slobodne termine, cene, trajanje i preklapanja računa običan Python kod (`api/app/core`). Model samo poziva alate.
- **Duple rezervacije je nemoguće napraviti.** Brani ih EXCLUDE constraint u PostgreSQL-u, a ne provera u kodu.
- **Pravila sprovodi backend, ne prompt.** Rezervacija, otkazivanje i pomeranje se izvršavaju tek posle izričitog „da“ mušterije, a tuđe rezervacije agent ne može da vidi.
- **Radi i sa malim lokalnim modelom.** Mali modeli greše, pa su argumenti alata strogo validirani, datumi poput „sutra posle 5“ se tumače u kodu, a eval skup poredi modele.

## Kako radi

```
Sajt (Next.js)  →  FastAPI  →  Agent (tool loop)  →  MCP server (alati)  →  Booking core  →  PostgreSQL
                                     ↓                                                          ↑
                              Ollama (lokalni LLM)                                   Worker (podsetnici, lista čekanja)
```

## Tehnologije

Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 17, FastMCP · Next.js (App Router), React, TypeScript · Ollama (`qwen3.5:4b`) · Docker Compose, Mailpit (lokalni mejl)

## Pokretanje

Potrebni su [Docker Desktop](https://www.docker.com/products/docker-desktop/) i [Ollama](https://ollama.com/).

```bash
ollama pull qwen3.5:4b          # preporuka: OLLAMA_CONTEXT_LENGTH=8192
cp .env.example .env
docker compose --profile app up --build
```

Zatim postavi lozinku za panel (najmanje 8 karaktera):

```bash
docker compose --profile app exec api python -m app.admin.set_password owner@thecut.local
```

| Šta | Adresa |
|---|---|
| Sajt i chat | http://localhost:3000 |
| Panel za osoblje | http://localhost:3000/panel |
| API (dokumentacija) | http://localhost:8000/docs |
| Mejlovi (Mailpit) | http://localhost:8025 |
| Pregled baze (Adminer) | http://localhost:8080 |

API sam primeni migracije i upiše početne podatke (usluge, frizeri, radno vreme). Ako API u kontejneru ne vidi Ollamu, pokreni Ollamu sa `OLLAMA_HOST=0.0.0.0`.

### Razvoj bez kontejnera za aplikaciju

Docker pokreće samo bazu i Mailpit, a API, worker i sajt rade lokalno (potrebni su [uv](https://docs.astral.sh/uv/) i Node.js 22+):

```bash
cp .env.example .env
docker compose up -d --wait                       # Postgres + Mailpit + Adminer

cd api
uv sync
uv run alembic upgrade head
uv run python -m app.seed
uv run uvicorn app.main:app --reload              # API na :8000
uv run python -m app.worker                       # u drugom terminalu: podsetnici i lista čekanja

cd web
npm install
npm run dev                                       # sajt na :3000
```

Razgovor sa agentom i u terminalu: `uv run python -m app.agent.cli`.

## Testovi i eval

```bash
cd api
uv run pytest                                     # 247 testova, traži pokrenut Postgres
uv run python -m evals.run --model qwen3.5:4b     # razgovori sa pravim modelom (spor na CPU-u)
```

Testovi pokrivaju radno vreme i pauze, buffer između termina, prelazak na zimsko računanje vremena, istovremene pokušaje rezervacije istog termina, otkazivanje i pomeranje, listu čekanja, podsetnike i panel. Eval skup (`api/evals/`, 22 scenarija na srpskom i engleskom) proverava da agent poziva prave alate i da nikad ne rezerviše bez potvrde. Poslednji rezultat: **`qwen3.5:4b` prošao 22/22** (rezervacije, upravljanje rezervacijom, bezbednost, napadi tipa „prikaži sve rezervacije“). Rezultati se čuvaju lokalno u `api/evals/results/` (nije u repou).

## Struktura

```
api/app/core/     booking logika (dostupnost, hold, potvrda, otkazivanje, pomeranje, OTP, lista čekanja)
api/app/mcp/      FastMCP server sa 12 alata za zakazivanje
api/app/agent/    orchestrator, LLM klijent, prompt, ograda potvrde
api/app/channels/ web chat (stream, kartice)
api/app/admin/    panel API (prijava, raspored, admin)
api/app/worker/   podsetnici, lista čekanja, slanje mejlova
api/tests/        pytest        api/evals/   eval modela
web/              Next.js: sajt + chat, /booking/<token>, /waitlist/<token>, /panel
```

Detaljan plan, šema baze i doneta odluke su u [Project_plan.MD](Project_plan.MD). Sva podešavanja su u `.env` (vidi [.env.example](.env.example)).
