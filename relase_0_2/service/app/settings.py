"""Выбор модели механика. Живёт в общем Postgres, а не в SQLite сервиса web."""

import psycopg

from .config import DATABASE_URL

ROLE = "mechanic"

_TABLE = """
CREATE TABLE IF NOT EXISTS mechanic_settings(
  role text primary key, provider_id text not null, model_id text not null,
  updated_at timestamptz not null default now());
"""

_ready = False


class SettingsError(RuntimeError):
    """Хранилище выбора модели недоступно."""


def _dsn() -> str:
    # В base/ DSN приходит в формате SQLAlchemy: psycopg его не понимает.
    dsn = DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)
    if not dsn:
        raise SettingsError("DATABASE_URL не задан: выбор модели недоступен")
    return dsn


def _unavailable(exc: Exception) -> SettingsError:
    # Текст ошибки драйвера может содержать хост и пользователя: наружу только класс.
    return SettingsError(f"хранилище настроек недоступно ({exc.__class__.__name__})")


def _execute(sql: str, params: tuple = ()) -> list[tuple]:
    global _ready
    try:
        con = psycopg.connect(_dsn(), connect_timeout=5)
    except (psycopg.Error, OSError) as exc:
        raise _unavailable(exc) from None
    try:
        with con:
            if not _ready:
                con.execute(_TABLE)
                _ready = True
            cur = con.execute(sql, params)
            # Команды (INSERT/DELETE) не дают записей: у них description is None.
            return cur.fetchall() if cur.description else []
    except (psycopg.Error, OSError) as exc:
        _ready = False  # следующий запрос заново создаст таблицу
        raise _unavailable(exc) from None
    finally:
        con.close()


def get_selection(role: str = ROLE) -> tuple[str, str] | None:
    rows = _execute("SELECT provider_id, model_id FROM mechanic_settings WHERE role = %s", (role,))
    return (rows[0][0], rows[0][1]) if rows else None


def set_selection(provider_id: str | None, model_id: str | None,
                  role: str = ROLE) -> tuple[str, str] | None:
    if not provider_id and not model_id:
        _execute("DELETE FROM mechanic_settings WHERE role = %s", (role,))
        return None
    _execute(
        "INSERT INTO mechanic_settings(role, provider_id, model_id, updated_at)"
        " VALUES(%s, %s, %s, now())"
        " ON CONFLICT(role) DO UPDATE SET provider_id = excluded.provider_id,"
        " model_id = excluded.model_id, updated_at = now()",
        (role, provider_id, model_id))
    return (provider_id, model_id)
