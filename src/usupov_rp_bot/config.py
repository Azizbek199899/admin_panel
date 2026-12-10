import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    bot_token: str
    owner_telegram_ids: tuple[int, ...]
    invite_pepper: str
    database_path: str


def parse_owner_ids(raw: str) -> tuple[int, ...]:
    parts = [part.strip() for part in raw.split(",")]
    if not parts or any(not part for part in parts):
        raise ValueError("OWNER_TELEGRAM_IDS должен содержать ID через запятую")
    try:
        owner_ids = tuple(dict.fromkeys(int(part) for part in parts))
    except ValueError as error:
        raise ValueError("OWNER_TELEGRAM_IDS должен содержать только целые числа через запятую") from error
    if any(owner_id <= 0 for owner_id in owner_ids):
        raise ValueError("Каждый Telegram ID должен быть положительным числом")
    return owner_ids


def load_settings() -> Settings:
    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(project_root / ".env")
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    invite_pepper = os.getenv("INVITE_PEPPER", "").strip()
    owner_ids_raw = os.getenv("OWNER_TELEGRAM_IDS", os.getenv("OWNER_TELEGRAM_ID", "")).strip()

    if not bot_token:
        raise ValueError("BOT_TOKEN отсутствует. Заполните .env по образцу .env.example")
    if len(invite_pepper) < 32 or invite_pepper == "replace-with-a-random-secret":
        raise ValueError("Укажите случайный INVITE_PEPPER длиной не менее 32 символов")
    owner_telegram_ids = parse_owner_ids(owner_ids_raw)

    database_path = os.getenv("DATABASE_PATH", "data/usupov.sqlite3")
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    return Settings(bot_token, owner_telegram_ids, invite_pepper, database_path)