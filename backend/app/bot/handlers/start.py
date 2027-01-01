import html

from aiogram import Router
from aiogram.filters import Command, CommandStart
from aiogram.fsm.context import FSMContext
from aiogram.types import Message

from app.bot.keyboards.main import build_main_keyboard
from app.config import get_settings
from app.db.session import get_session_factory
from app.repositories.users import UserRepository

router = Router(name="start")


@router.message(CommandStart())
async def handle_start(message: Message, state: FSMContext) -> None:
    if message.from_user is None:
        return

    await state.clear()

    session_factory = get_session_factory()
    async with session_factory() as session:
        repo = UserRepository(session)
        await repo.upsert_telegram_user(
            telegram_id=message.from_user.id,
            username=message.from_user.username,
            first_name=message.from_user.first_name,
        )
        await session.commit()

    settings = get_settings()
    greeting_name = html.escape(message.from_user.first_name or "друг")
    text = (
        f"Привет, <b>{greeting_name}</b>! Это твой личный дневник заметок.\n\n"
        "Как можно сохранять заметки:\n"
        "• Нажми <b>➕ Создать заметку</b> — пошагово добавим фото, название, описание и теги.\n"
        "• Или просто <b>отправь фото / альбом</b> в чат — заметка сохранится сразу, "
        "а я предложу выбрать теги.\n\n"
        "Все заметки, поиск, фильтры по тегам и галерея доступны в кнопке "
        "<b>📓 Открыть заметки</b>."
    )
    await message.answer(
        text=text,
        reply_markup=build_main_keyboard(settings.webapp_url),
    )


@router.message(Command("help"))
async def handle_help(message: Message) -> None:
    settings = get_settings()
    text = (
        "<b>Команды и режимы:</b>\n"
        "• /start — главное меню и сброс текущего действия\n"
        "• <b>➕ Создать заметку</b> — пошаговое создание с фото, названием, описанием и тегами\n"
        "• <b>Фото или альбом прямо в чат</b> — быстрое сохранение с выбором тегов\n"
        "• <b>📓 Открыть заметки</b> — Mini App с таймлайном, сеткой, поиском и галереей"
    )
    await message.answer(
        text=text,
        reply_markup=build_main_keyboard(settings.webapp_url),
    )
