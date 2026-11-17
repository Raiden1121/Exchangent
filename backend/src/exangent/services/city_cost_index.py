"""Accept only licensed, location-matched relative cost indexes."""

from typing import Protocol

from exangent.adapters.school_store import SchoolStore
from exangent.domain.city_cost_index import CityCostIndex
from exangent.domain.school_identity import normalize_identity_name


class CityCostIndexProvider(Protocol):
    def fetch(self, country: str, city: str) -> CityCostIndex | None: ...


class CityCostIndexService:
    def __init__(self, store: SchoolStore, provider: CityCostIndexProvider):
        self.store = store
        self.provider = provider

    def lookup(self, country: str, city: str) -> CityCostIndex | None:
        index = self.provider.fetch(country, city)
        if index is None:
            return None
        if (
            normalize_identity_name(index.city) != normalize_identity_name(city)
            or index.country.strip().casefold() != country.strip().casefold()
            or index.licence_status not in {"authorized_api", "open_data"}
            or not index.baseline.strip()
            or not index.period.strip()
            or index.source_url.scheme != "https"
            or not index.observed_at
        ):
            return None
        self.store.save_city_index(index)
        return index
