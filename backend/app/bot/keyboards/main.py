from aiogram.types import KeyboardButton, ReplyKeyboardMarkup, WebAppInfo

BTN_CREATE_NOTE = "➕ Создать заметку"
BTN_OPEN_APP = "📓 Открыть заметки"


def build_main_keyboard(webapp_url: str) -> ReplyKeyboardMarkup:
    rows: list[list[KeyboardButton]] = [
        [KeyboardButton(text=BTN_CREATE_NOTE)],
    ]
    if webapp_url.startswith("https://"):
        rows.append(
            [KeyboardButton(text=BTN_OPEN_APP, web_app=WebAppInfo(url=webapp_url))]
        )

    return ReplyKeyboardMarkup(
        keyboard=rows,
        resize_keyboard=True,
        is_persistent=True,
    )
