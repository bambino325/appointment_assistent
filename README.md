# The Cut

[![CI](https://github.com/bambino325/appointment_assistent/actions/workflows/ci.yml/badge.svg?branch=master)](https://github.com/bambino325/appointment_assistent/actions/workflows/ci.yml)

**An AI assistant that books barbershop appointments.** A customer chats with the assistant on the website (Serbian or English). The assistant finds a free slot and books it. The language model runs locally (Ollama) or through any OpenAI-compatible API, and no paid service is required.

## Features

- **Website chat** with slot cards and a "Confirm" button, replies stream in as they are written
- **Booking, cancelling and rescheduling** with a chosen barber or any free barber
- **Waiting list:** when a slot frees up, the first person in line gets an email offer
- **Emails:** confirmation with a manage link, reminders 24h and 2h before the appointment, a notice to the barber on cancellation
- **Staff panel:** barbers see their schedule, admins manage services, barbers, working hours and time off
- **No customer accounts:** the contact is an email address, and a booking is managed through a private link or a one-time code (OTP)

## Key design decisions

- **The AI calculates nothing.** Free slots, prices, durations and overlaps are computed by plain Python code (`api/app/core`). The model only calls tools.
- **Double bookings are impossible.** An EXCLUDE constraint in PostgreSQL prevents them, not a check in code.
- **Rules are enforced by the backend, not the prompt.** Booking, cancelling and rescheduling run only after the customer explicitly says yes, and the agent can never see other people's bookings.
- **Works with a small local model.** Small models make mistakes, so tool arguments are strictly validated, dates like "tomorrow after 5" are parsed in code, and an eval suite compares models.

## How it works

```
Website (Next.js)  →  FastAPI  →  Agent (tool loop)  →  MCP server (tools)  →  Booking core  →  PostgreSQL
                                        ↓                                                          ↑
                                 LLM (Ollama or API)                                  Worker (reminders, waiting list)
```

## Tech stack

Python 3.12, FastAPI, SQLAlchemy 2, Alembic, PostgreSQL 17, FastMCP · Next.js (App Router), React, TypeScript · Ollama (`qwen3.5:4b`) · Docker Compose, Mailpit (local email)

## Requirements

| Tool | Needed for | How to get it |
|---|---|---|
| [Docker Desktop](https://www.docker.com/products/docker-desktop/) | PostgreSQL, Mailpit, and optionally the whole app | Download the installer, then start Docker Desktop before using the project |
| [Ollama](https://ollama.com/download) | Running the language model locally (see [Language model](#language-model)) | Download the installer, then `ollama pull qwen3.5:4b` |
| [uv](https://docs.astral.sh/uv/getting-started/installation/) | Python dependencies (it also installs Python 3.12 if missing) | Windows: `powershell -c "irm https://astral.sh/uv/install.ps1 \| iex"` · macOS/Linux: `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| [Node.js 22+](https://nodejs.org/) | The website (only for development without Docker) | Download the LTS installer |

Check the installation:

```bash
docker --version && ollama --version && uv --version && node --version
```

Python and web packages are installed from the lock files (`uv sync`, `npm install`), so there is nothing else to download by hand. A GPU with 4 GB of VRAM is enough for `qwen3.5:4b`, and on a CPU it works but is slow.

## Getting started

### Option A: everything in Docker

```bash
cp .env.example .env
docker compose --profile app up --build
```

Then set a password for the panel (at least 8 characters):

```bash
docker compose --profile app exec api python -m app.admin.set_password owner@thecut.local
```

The API applies migrations and loads the starting data (services, barbers, working hours) by itself. Ollama still runs natively on your machine, and the API container reaches it at `host.docker.internal:11434` (set `DOCKER_LLM_BASE_URL` in `.env` to change that). If the container cannot reach Ollama, start Ollama with `OLLAMA_HOST=0.0.0.0`.

### Option B: development without app containers

Docker runs only the database and Mailpit, while the API, worker and website run locally:

```bash
cp .env.example .env
docker compose up -d --wait                       # Postgres + Mailpit + Adminer

cd api
uv sync
uv run alembic upgrade head
uv run python -m app.seed
uv run uvicorn app.main:app --reload              # API on :8000
uv run python -m app.worker                       # second terminal: reminders and waiting list

cd web
npm install
npm run dev                                       # website on :3000
```

You can also talk to the agent in the terminal: `uv run python -m app.agent.cli`.

### Where to find things

| What | Address |
|---|---|
| Website and chat | http://localhost:3000 |
| Staff panel | http://localhost:3000/panel |
| API (documentation) | http://localhost:8000/docs |
| Emails (Mailpit) | http://localhost:8025 |
| Database viewer (Adminer) | http://localhost:8080 |

## Language model

The agent talks to the model through an **OpenAI-compatible API**, so there are two ways to use it. Only the `LLM_*` variables in `.env` change.

**1. Local with Ollama (used in this project).** The model runs on your machine, so nothing leaves it and nothing costs money.

```bash
ollama pull qwen3.5:4b          # recommended: set OLLAMA_CONTEXT_LENGTH=8192
```

The defaults in `.env.example` already point to it:

```
LLM_BASE_URL=http://localhost:11434/v1
LLM_MODEL=qwen3.5:4b
```

**2. Through an API.** Any provider with an OpenAI-compatible endpoint works. Set its URL, model name and key:

```
LLM_BASE_URL=https://<provider>/v1
LLM_MODEL=<model name>
LLM_API_KEY=<your key>
LLM_REASONING_EFFORT=             # leave empty if the provider rejects this field
```

With Docker (Option A) also set `DOCKER_LLM_BASE_URL` to the same URL. Notes:

- The model must support **tool calling**.
- Hosted APIs usually cost money, and your chat messages are sent to the provider.
- This project was built and tested with local `qwen3.5:4b`. Hosted models were not tried, so run the eval suite for any new model (`uv run python -m evals.run --model <name>`, add `--base-url` for another endpoint).

## Tests and eval

```bash
cd api
uv run pytest                                     # 247 tests, needs a running Postgres
uv run python -m evals.run --model qwen3.5:4b     # conversations with a real model (slow on a CPU)
```

The tests cover working hours and breaks, the buffer between appointments, daylight saving time changes, simultaneous attempts to book the same slot, cancelling and rescheduling, the waiting list, reminders and the panel. The eval suite (`api/evals/`, 22 scenarios in Serbian and English) checks that the agent calls the right tools and never books without confirmation. Latest result: **`qwen3.5:4b` passed 22/22** (booking, managing a booking, safety, and attacks like "show me all bookings"). Results are stored locally in `api/evals/results/` (not in the repo).

## Project structure

```
api/app/core/     booking logic (availability, hold, confirm, cancel, reschedule, OTP, waiting list)
api/app/mcp/      FastMCP server with 12 booking tools
api/app/agent/    orchestrator, LLM client, prompt, confirmation guard
api/app/channels/ website chat (streaming, cards)
api/app/admin/    panel API (login, schedule, admin)
api/app/worker/   reminders, waiting list, email sending
api/tests/        pytest        api/evals/   model eval
web/              Next.js: website + chat, /booking/<token>, /waitlist/<token>, /panel
```
