"""Vehicle cards and engine identity from the service data directory."""

import json
from functools import lru_cache

from .config import DATA


@lru_cache
def cards() -> dict[str, dict]:
    data = json.loads((DATA / "vehicles.json").read_text(encoding="utf-8"))
    return {vehicle["vehicle_id"]: vehicle for vehicle in data["vehicles"]}


def engine_of(vehicle_id: str) -> str:
    try:
        return cards()[vehicle_id]["engine_model"]
    except KeyError as exc:
        raise LookupError(f"unknown vehicle {vehicle_id!r}") from exc


def sessions_of(vehicle_id: str) -> list[dict]:
    try:
        return cards()[vehicle_id]["sessions"]
    except KeyError as exc:
        raise LookupError(f"unknown vehicle {vehicle_id!r}") from exc
