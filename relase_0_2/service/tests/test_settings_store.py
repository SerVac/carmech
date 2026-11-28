"""Хранилище выбора модели на фейковом psycopg: живой Postgres не нужен."""

import psycopg
import pytest

from app import settings


class FakeCursor:
    """Курсор psycopg 3: у команд (CREATE/INSERT/DELETE) description отсутствует."""

    def __init__(self, rows=None):
        self.rows = rows
        self.description = None if rows is None else [("provider_id",), ("model_id",)]

    def fetchall(self):
        if self.description is None:
            raise AssertionError("fetchall on command without records")
        return self.rows


class FakeConnection:
    def __init__(self, rows=None):
        self.rows = rows
        self.executed = []
        self.closed = False

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=()):
        self.executed.append((sql.strip().split()[0].upper(), params))
        return FakeCursor(self.rows if sql.lstrip().upper().startswith("SELECT") else None)

    def close(self):
        self.closed = True


@pytest.fixture
def fake_db(monkeypatch):
    monkeypatch.setattr(settings, "DATABASE_URL", "postgresql://fake:fake@fake:5432/kb")
    monkeypatch.setattr(settings, "_ready", False)
    return []


def connect_to(monkeypatch, connection):
    def connect(dsn, connect_timeout):
        assert "postgresql+psycopg://" not in dsn and connect_timeout == 5
        return connection

    monkeypatch.setattr(settings.psycopg, "connect", connect)
    return connection


def test_set_selection_writes_without_fetching_command_rows(fake_db, monkeypatch):
    connection = connect_to(monkeypatch, FakeConnection())
    assert settings.set_selection("ai302", "m") == ("ai302", "m")
    assert connection.executed[0][0] == "CREATE"  # таблица создаётся лениво
    assert connection.executed[-1] == ("INSERT", ("mechanic", "ai302", "m"))
    assert connection.closed


def test_reset_deletes_without_fetching_command_rows(fake_db, monkeypatch):
    connection = connect_to(monkeypatch, FakeConnection())
    assert settings.set_selection(None, None) is None
    assert connection.executed[-1] == ("DELETE", ("mechanic",))


def test_get_selection_reads_rows(fake_db, monkeypatch):
    connect_to(monkeypatch, FakeConnection(rows=[("ai302", "m")]))
    assert settings.get_selection() == ("ai302", "m")
    connect_to(monkeypatch, FakeConnection(rows=[]))
    assert settings.get_selection() is None


def test_connect_error_becomes_settings_error(fake_db, monkeypatch):
    def down(dsn, connect_timeout):
        raise psycopg.OperationalError("no route to host")

    monkeypatch.setattr(settings.psycopg, "connect", down)
    with pytest.raises(settings.SettingsError):
        settings.set_selection("ai302", "m")


def test_write_error_resets_ready_and_closes_connection(fake_db, monkeypatch):
    class Broken(FakeConnection):
        def execute(self, sql, params=()):
            if sql.lstrip().upper().startswith("INSERT"):
                raise psycopg.OperationalError("connection lost")
            return super().execute(sql, params)

    connection = connect_to(monkeypatch, Broken())
    monkeypatch.setattr(settings, "_ready", True)  # чтобы увидеть сброс флага
    with pytest.raises(settings.SettingsError):
        settings.set_selection("ai302", "m")
    assert settings._ready is False
    assert connection.closed
