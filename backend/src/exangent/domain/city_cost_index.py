"""A dated relative city price index, never a student monthly budget."""

from datetime import date
from typing import Literal

from pydantic import BaseModel, Field, HttpUrl


class CityCostIndex(BaseModel):
    city: str = Field(min_length=1)
    country: str = Field(min_length=1)
    metric: Literal["cost_of_living_index", "cost_of_living_plus_rent_index"]
    value: float = Field(gt=0)
    baseline: str = Field(min_length=1)
    includes_rent: bool
    period: str = Field(min_length=1)
    source_url: HttpUrl
    provider: str = Field(min_length=1)
    observed_at: date
    licence_status: Literal["authorized_api", "open_data"]
