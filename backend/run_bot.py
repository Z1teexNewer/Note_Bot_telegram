import asyncio
import logging

from aiogram import Bot, Dispatcher
from aiogram.client.default import DefaultBotProperties
from aiogram.enums import ParseMode

from app.bot.fsm_storage import PostgresFSMStorage
from app.bot.handlers.start import router as start_router
from app.config import get_settings
from app.db.session import check_db_connection, dispose_engine, get_session_factory

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)-7s | %(name)s | %(message)s",
)
logger = logging.getLogger("note_bot.bot")


def create_dispatcher() -> Dispatcher:
    storage = PostgresFSMStorage(session_factory=get_session_factory())
    dp = Dispatcher(storage=storage)
    dp.include_router(start_router)
    return dp


async def main() -> None:
    settings = get_settings()
    db_version = await check_db_connection()
    logger.info("PostgreSQL connected: %s", db_version.split(",")[0])

    bot = Bot(
        token=settings.bot_token,
        default=DefaultBotProperties(parse_mode=ParseMode.HTML),
    )
    dp = create_dispatcher()

    try:
        me = await bot.get_me()
        logger.info("Starting bot polling as @%s (id=%s)", me.username, me.id)
        await dp.start_polling(bot)
    finally:
        await bot.session.close()
        await dispose_engine()
        logger.info("Bot stopped cleanly.")


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
