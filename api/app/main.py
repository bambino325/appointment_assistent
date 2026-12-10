from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.admin import routes as admin
from app.channels import web
from app.config import get_settings
from app.core.errors import (
    BookingError,
    HoldExpired,
    InvalidInput,
    InvalidState,
    NotAuthorized,
    NotFound,
    SlotUnavailable,
    TooLateToChange,
)
from app.routers import health, public

# Greške booking core-a kao HTTP statusi za javne rute.
_STATUS: dict[type[BookingError], int] = {
    NotFound: 404,
    NotAuthorized: 404,  # isto kao "ne postoji": ne otkrivamo da li token/rezervacija postoje
    InvalidInput: 422,
    SlotUnavailable: 409,
    HoldExpired: 409,
    InvalidState: 409,
    TooLateToChange: 409,
}


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    yield
    await web.close_orchestrator()


app = FastAPI(title="The Cut - Appointment API", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[get_settings().web_base_url.rstrip("/")],
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Content-Type", "Authorization"],
)


@app.exception_handler(BookingError)
async def booking_error_handler(_: Request, exc: BookingError) -> JSONResponse:
    status = next((code for cls, code in _STATUS.items() if isinstance(exc, cls)), 400)
    return JSONResponse({"code": exc.code, "detail": exc.message}, status_code=status)


app.include_router(health.router)
app.include_router(public.router)
app.include_router(web.router)
app.include_router(admin.router)
