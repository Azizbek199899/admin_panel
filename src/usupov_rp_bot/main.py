import logging

from aiogram import Bot, Dispatcher
from aiogram.fsm.storage.memory import MemoryStorage

from .config import load_settings
from .database import Database
from .handlers import attach_handlers, attach_moderation_handlers


async def run() -> None:
    logging.basicConfig(level=logging.INFO)
    settings = load_settings()
    database = Database(settings.database_path, settings.invite_pepper)
    await database.initialize(settings.owner_telegram_ids)
    bot = Bot(token=settings.bot_token)
    dispatcher = Dispatcher(storage=MemoryStorage())
    dispatcher.include_router(attach_handlers(database))
    dispatcher.include_router(attach_moderation_handlers(database))
    await dispatcher.start_polling(bot, allowed_updates=dispatcher.resolve_used_update_types())