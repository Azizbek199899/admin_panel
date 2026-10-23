import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv


@dataclass(frozen=True)
class Settings:
    bot_token: str
    owner_telegram_id: int
    invite_pepper: str
    database_path: str


def load_settings() -> Settings:
    project_root = Path(__file__).resolve().parents[2]
    load_dotenv(project_root / ".env")
    bot_token = os.getenv("BOT_TOKEN", "").strip()
    invite_pepper = os.getenv("INVITE_PEPPER", "").strip()
    owner_id = os.getenv("OWNER_TELEGRAM_ID", "").strip()

    if not bot_token:
        raise ValueError("BOT_TOKEN отсутствует. Заполните .env по образцу .env.example")
    if len(invite_pepper) < 32 or invite_pepper == "replace-with-a-random-secret":
        raise ValueError("Укажите случайный INVITE_PEPPER длиной не менее 32 символов")
    try:
        owner_telegram_id = int(owner_id)
    except ValueError as error:
        raise ValueError("OWNER_TELEGRAM_ID должен быть целым числом") from error

    database_path = os.getenv("DATABASE_PATH", "data/usupov.sqlite3")
    Path(database_path).parent.mkdir(parents=True, exist_ok=True)
    return Settings(bot_token, owner_telegram_id, invite_pepper, database_path)