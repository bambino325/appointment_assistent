"""Ulazni modeli panel API-ja."""

from datetime import datetime, time
from decimal import Decimal
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints, model_validator

from app.models import Role

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Email = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True, to_lower=True, max_length=255, pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
    ),
]
Description = Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)]
Duration = Annotated[int, Field(ge=5, le=480)]  # minuta
Price = Annotated[Decimal, Field(ge=0, max_digits=10, decimal_places=2)]  # EUR


class _Patch(BaseModel):
    """Delimična izmena: polje se ili izostavlja ili ima vrednost (`null` samo gde je dozvoljen)."""

    _nullable: tuple[str, ...] = ()

    @model_validator(mode="after")
    def no_explicit_nulls(self):
        for field in self.model_fields_set:
            if field not in self._nullable and getattr(self, field) is None:
                raise ValueError(f"{field} ne sme biti prazno")
        return self


class LoginIn(BaseModel):
    email: str = Field(max_length=255)
    password: str = Field(max_length=200)


class ServiceIn(BaseModel):
    name: Name
    description: Description | None = None
    duration_minutes: Duration
    price_eur: Price


class ServicePatch(_Patch):
    _nullable = ("description",)

    name: Name | None = None
    description: Description | None = None
    duration_minutes: Duration | None = None
    price_eur: Price | None = None
    active: bool | None = None


class EmployeeIn(BaseModel):
    first_name: Name
    last_name: Name
    email: Email
    role: Role = Role.barber
    service_ids: list[int] = Field(default_factory=list, max_length=100)


class EmployeePatch(_Patch):
    """Uloga se ne menja: za drugu ulogu se pravi nov nalog."""

    first_name: Name | None = None
    last_name: Name | None = None
    email: Email | None = None
    active: bool | None = None
    service_ids: list[int] | None = Field(default=None, max_length=100)


class IntervalIn(BaseModel):
    weekday: int = Field(ge=0, le=6)  # 0 = ponedeljak
    start_time: time
    end_time: time


class WorkingHoursIn(BaseModel):
    intervals: list[IntervalIn] = Field(max_length=50)


class TimeOffIn(BaseModel):
    """Vreme bez zone se tumači kao lokalno vreme salona."""

    start_at: datetime
    end_at: datetime
    reason: Annotated[str, StringConstraints(strip_whitespace=True, max_length=255)] | None = None
