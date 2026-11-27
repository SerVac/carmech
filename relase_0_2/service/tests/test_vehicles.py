import pytest

from app import vehicles


def test_engine_model_comes_from_each_zmz_vehicle_card():
    card_engines = {card["engine_model"] for card in vehicles.cards().values()}
    for model in ("ЗМЗ-40904.10", "ЗМЗ-40905.10"):
        assert model in card_engines
        vehicle_id = next(
            vehicle_id for vehicle_id, card in vehicles.cards().items()
            if card["engine_model"] == model
        )
        assert vehicles.engine_of(vehicle_id) == model


def test_unknown_engine_model_is_left_for_base_to_validate(monkeypatch):
    monkeypatch.setattr(vehicles, "cards", lambda: {
        "unknown-vehicle": {"engine_model": "unknown-engine"},
    })
    assert vehicles.engine_of("unknown-vehicle") == "unknown-engine"
    with pytest.raises(LookupError):
        vehicles.engine_of("missing-vehicle")
