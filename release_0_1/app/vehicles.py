"""Карточки ТС из data/vehicles.json и руководства по двигателю."""

import json
from functools import lru_cache

from .config import DATA

MANUALS = {
    "ЯМЗ-236М2": ("236-3902150-Б РЭ", "236.01.01 РК"),
    "ЯМЗ-536": ("536.3902150 РЭ", "536.01.02 РК"),
    "ЗМЗ-5234.10": ("Двигатели ЗМЗ-5234.10 со сцеплением. Руководство по ремонту",),
    "ЗМЗ-40904.10": (
        "Руководство по эксплуатации, техническому обслуживанию и ремонту ЗМЗ-40904.10 и ЗМЗ-40905.10",
    ),
    "ЗМЗ-40905.10": (
        "Руководство по эксплуатации, техническому обслуживанию и ремонту ЗМЗ-40904.10 и ЗМЗ-40905.10",
    ),
}


@lru_cache
def cards() -> dict[str, dict]:
    data = json.loads((DATA / "vehicles.json").read_text(encoding="utf-8"))
    return {v["vehicle_id"]: v for v in data["vehicles"]}


def engine_of(vehicle_id: str) -> str:
    engine = cards()[vehicle_id]["engine_model"]
    if engine not in MANUALS:
        raise LookupError(f"нет руководства для двигателя {engine!r}")
    return engine


def manuals_of(vehicle_id: str) -> tuple[str, ...]:
    return MANUALS[engine_of(vehicle_id)]


def sessions_of(vehicle_id: str) -> list[dict]:
    return cards()[vehicle_id]["sessions"]
