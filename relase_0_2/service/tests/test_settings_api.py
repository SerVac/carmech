from fastapi.testclient import TestClient
import psycopg
import pytest

from app import main, opencode_client, settings

MODELS = [
    {"provider_id": "ai302", "id": "haiku", "name": "Haiku", "tools": True},
    {"provider_id": "ai302", "id": "plain", "name": "Plain", "tools": False},
]


def _boom(*args, **kwargs):
    raise RuntimeError("нет связи с OpenCode")


def test_models_are_proxied(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", lambda: MODELS)
    response = TestClient(main.app).get("/api/models")
    assert response.status_code == 200
    assert response.json() == MODELS


def test_models_unavailable_is_503(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", _boom)
    assert TestClient(main.app).get("/api/models").status_code == 503


def test_config_is_empty_by_default(monkeypatch):
    monkeypatch.setattr(settings, "get_selection", lambda role="mechanic": None)
    response = TestClient(main.app).get("/api/mechanic/config")
    assert response.status_code == 200
    assert response.json() == {"role": "mechanic", "provider_id": None, "model_id": None}


def test_valid_pair_is_saved(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", lambda: MODELS)
    saved = []
    monkeypatch.setattr(settings, "set_selection",
                        lambda provider, model: saved.append((provider, model)))
    response = TestClient(main.app).put("/api/mechanic/config",
                                        json={"provider_id": "ai302", "model_id": "haiku"})
    assert response.status_code == 200
    assert response.json() == {"role": "mechanic", "provider_id": "ai302", "model_id": "haiku"}
    assert saved == [("ai302", "haiku")]


def test_model_without_tools_is_rejected_and_not_saved(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", lambda: MODELS)
    saved = []
    monkeypatch.setattr(settings, "set_selection", lambda *args: saved.append(args))
    response = TestClient(main.app).put("/api/mechanic/config",
                                        json={"provider_id": "ai302", "model_id": "plain"})
    assert response.status_code == 400
    assert "инструмент" in response.json()["detail"]
    assert saved == []


def test_unknown_model_is_400_and_not_saved(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", lambda: MODELS)
    saved = []
    monkeypatch.setattr(settings, "set_selection", lambda *args: saved.append(args))
    response = TestClient(main.app).put("/api/mechanic/config",
                                        json={"provider_id": "ai302", "model_id": "ghost"})
    assert response.status_code == 400
    assert saved == []


def test_half_pair_is_400_without_catalog_or_save(monkeypatch):
    called = []
    monkeypatch.setattr(opencode_client, "list_models", lambda: called.append("catalog") or MODELS)
    monkeypatch.setattr(settings, "set_selection", lambda *args: called.append("save"))
    client = TestClient(main.app)
    for body in ({"provider_id": "ai302"}, {"model_id": "haiku"}):
        assert client.put("/api/mechanic/config", json=body).status_code == 400
    assert called == []


def test_reset_clears_selection_without_opencode(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", _boom)
    saved = []
    monkeypatch.setattr(settings, "set_selection",
                        lambda provider, model: saved.append((provider, model)))
    response = TestClient(main.app).put("/api/mechanic/config",
                                        json={"provider_id": None, "model_id": None})
    assert response.status_code == 200
    assert response.json() == {"role": "mechanic", "provider_id": None, "model_id": None}
    assert saved == [(None, None)]


def test_unavailable_settings_store_is_503(monkeypatch):
    def down(*args, **kwargs):
        raise settings.SettingsError("хранилище настроек недоступно")

    monkeypatch.setattr(settings, "get_selection", down)
    assert TestClient(main.app).get("/api/mechanic/config").status_code == 503


def test_unavailable_store_blocks_save_and_reset(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", lambda: MODELS)

    def down(*args, **kwargs):
        raise settings.SettingsError("хранилище настроек недоступно")

    monkeypatch.setattr(settings, "set_selection", down)
    client = TestClient(main.app)
    assert client.put("/api/mechanic/config",
                      json={"provider_id": "ai302", "model_id": "haiku"}).status_code == 503
    assert client.put("/api/mechanic/config",
                      json={"provider_id": "", "model_id": ""}).status_code == 503


def test_settings_error_text_hides_dsn_and_credentials(monkeypatch):
    dsn = "postgresql+psycopg://secret_user:secret_password@no-such-host.invalid:5432/kb"
    monkeypatch.setattr(settings, "DATABASE_URL", dsn)

    def down(actual_dsn, connect_timeout):
        # Драйвер вставляет DSN в свой текст; наружу он всё равно не должен попасть.
        raise psycopg.OperationalError(f"could not connect to {actual_dsn}")

    monkeypatch.setattr(settings.psycopg, "connect", down)
    with pytest.raises(settings.SettingsError) as error:
        settings.get_selection()
    text = str(error.value)
    for secret in ("postgresql://", "secret_user", "secret_password", "no-such-host.invalid"):
        assert secret not in text


def test_empty_database_url_raises_settings_error(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "")
    with pytest.raises(settings.SettingsError):
        settings.get_selection()


def test_settings_page_is_served():
    response = TestClient(main.app).get("/settings")
    assert response.status_code == 200
    assert "Применить" in response.text


def test_ids_are_trimmed_before_saving(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", lambda: MODELS)
    saved = []
    monkeypatch.setattr(settings, "set_selection",
                        lambda provider, model: saved.append((provider, model)))
    response = TestClient(main.app).put("/api/mechanic/config",
                                        json={"provider_id": " ai302 ", "model_id": " haiku "})
    assert response.status_code == 200
    assert saved == [("ai302", "haiku")]


def test_blank_strings_mean_reset_not_400(monkeypatch):
    monkeypatch.setattr(opencode_client, "list_models", _boom)
    saved = []
    monkeypatch.setattr(settings, "set_selection",
                        lambda provider, model: saved.append((provider, model)))
    response = TestClient(main.app).put("/api/mechanic/config",
                                        json={"provider_id": " ", "model_id": ""})
    assert response.status_code == 200
    assert response.json()["model_id"] is None
    assert saved == [(None, None)]
