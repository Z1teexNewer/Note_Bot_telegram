# Архитектура и план реализации: Telegram Note Bot + Mini App

> Документ фиксирует согласованную архитектуру, устройство ключевых узлов («раскрытие чёрного ящика»), схему базы данных, структуру проекта и поэтапный план разработки.

---

## 1. Утверждённые решения и стек

| Компонент | Решение |
|---|---|
| **Архитектура** | **Вариант Б: Раздельные процессы с общим ядром (Shared Core)** — `run_api.py` (FastAPI + статика Mini App) и `run_bot.py` (aiogram 3, long polling) используют общие `db/`, `repositories/`, `services/`, `storage/` |
| **Структура проекта** | **Вариант 1: Классическая слоистая структура (Layered)** |
| **Backend + Bot** | Python 3.11+, FastAPI, Uvicorn, aiogram 3, SQLAlchemy 2.0 (async + `asyncpg`), Alembic, Pydantic Settings, Pillow |
| **Frontend (Mini App)** | React, TypeScript, Vite |
| **База данных** | PostgreSQL (нативная установка, **без Docker**) |
| **Первичные ключи** | **UUIDv7** (упорядоченный по времени, непредсказуемый снаружи) |
| **Поиск** | **Гибрид `tsvector` (`russian`) + `pg_trgm`** (морфология + подстроки/начало слова через GIN-индексы) |
| **Жизненный цикл заметки** | Единое поле `status`: `active \| archived \| trashed` + `trashed_at`, отдельно `is_pinned` + `pinned_at` |
| **Хранение фото** | **Гибрид: локальный диск (`full.webp` + `thumb.webp`) + Telegram `file_id`** |
| **Мультиюзерность** | Строгая изоляция пользователей (каждый ведёт свои личные заметки; публичного шаринга ссылок нет) |
| **Публикация при разработке** | Бесплатный **Cloudflare Tunnel** (`cloudflared`) на один локальный порт FastAPI (`127.0.0.1:8000`) |

---

## 2. Общая схема взаимодействия

```mermaid
flowchart LR
    TG["Telegram App (Пользователь)"]
    CF["Cloudflare Tunnel (HTTPS)"]

    subgraph LocalHost["Локальная машина / будущий VPS (без Docker)"]
        API["Процесс 1: FastAPI (127.0.0.1:8000)\nREST API + Signed Media + React dist/"]
        BOT["Процесс 2: aiogram 3\nLong Polling + AlbumMiddleware + FSM"]
        CORE["Общее ядро\nservices/ + repositories/ + storage/"]
        PG[("PostgreSQL\nUUIDv7 + tsvector + pg_trgm + FSM")]
        DISK[("Локальный диск\ndata/media/{user}/{note}/")]
    end

    TG -- "Mini App (HTTPS + initData)" --> CF --> API
    TG <-- "Bot API (Long Polling)" --> BOT
    API --> CORE
    BOT --> CORE
    CORE --> PG
    CORE --> DISK
```

**Почему один порт и два процесса удобны без Docker:**
- Боту на `long polling` не нужен входящий порт — наружу через `cloudflared` пробрасывается **только** порт `8000` FastAPI.
- FastAPI отдаёт и `/api/v1/*`, и собранный React (`frontend/dist/`), поэтому **нет проблем с CORS** и не нужно два туннеля.
- Бот и API перезапускаются независимо, а бизнес-логика и проверки безопасности написаны ровно в одном месте (`services/` и `repositories/`).

---

## 3. Структура папок проекта

```text
note_bot/
├── architecture.md                # Этот документ
├── README.md                      # Инструкция по запуску и проверке
├── .env.example                   # Шаблон переменных окружения
├── .gitignore
├── scripts/
│   └── start_dev.ps1              # Удобный запуск API + Bot в Windows PowerShell
├── data/
│   └── media/                     # Локальное хранилище WebP (в .gitignore)
├── backend/
│   ├── pyproject.toml             # Зависимости Python
│   ├── alembic.ini                # Конфиг миграций
│   ├── run_api.py                 # Точка входа FastAPI (процесс 1)
│   ├── run_bot.py                 # Точка входа aiogram 3 (процесс 2)
│   ├── migrations/
│   │   ├── env.py
│   │   └── versions/
│   ├── tests/
│   │   ├── conftest.py
│   │   ├── test_notes_and_idor.py
│   │   └── test_api_security.py
│   └── app/
│       ├── config.py              # Pydantic Settings (.env)
│       ├── db/
│       │   ├── base.py            # Base, генератор UUIDv7, общие типы
│       │   ├── session.py         # Async engine и фабрика сессий
│       │   └── models.py          # 6 ORM-моделей таблиц
│       ├── repositories/          # SQL-слой (строго с user_id в каждом запросе)
│       │   ├── users.py
│       │   ├── tags.py
│       │   └── notes.py
│       ├── services/              # Бизнес-логика (единая для API и Бота)
│       │   ├── tags.py
│       │   ├── media.py
│       │   └── notes.py
│       ├── storage/
│       │   └── media_storage.py   # Диск, Pillow (WebP/thumb/EXIF), HMAC URL
│       ├── api/
│       │   ├── app.py             # Сборка FastAPI + раздача frontend/dist
│       │   ├── auth.py            # Верификация Telegram initData (HMAC)
│       │   ├── deps.py            # FastAPI Dependencies (DB session, current_user)
│       │   ├── schemas/
│       │   │   ├── tags.py
│       │   │   └── notes.py
│       │   └── routes/
│       │       ├── media.py
│       │       ├── tags.py
│       │       └── notes.py
│       └── bot/
│           ├── fsm_storage.py     # PostgresFSMStorage (без Redis)
│           ├── states.py          # Состояния FSM и быстрого тегирования
│           ├── middlewares/
│           │   └── album.py       # Склейка media_group_id без гонок
│           ├── keyboards/
│           │   ├── main.py
│           │   ├── tags.py
│           │   └── fsm.py
│           └── handlers/
│               ├── start.py
│               ├── quick_capture.py
│               └── create_fsm.py
└── frontend/                      # Mini App (React + TypeScript + Vite)
    ├── package.json
    ├── vite.config.ts
    ├── index.html
    └── src/
        ├── App.tsx
        ├── types/
        │   └── models.ts
        ├── api/
        │   └── client.ts          # Типизированный клиент + заголовок initData
        ├── styles/
        │   └── paper.css          # Тёплая «бумажная» дизайн-система
        ├── components/
        │   ├── NoteCard.tsx
        │   ├── FilterBar.tsx
        │   ├── PhotoGallery.tsx
        │   ├── PhotoLightbox.tsx
        │   ├── PhotoEditorStrip.tsx
        │   └── TagManagerModal.tsx
        └── features/
            ├── NotesFeed.tsx      # Таймлайн + Masonry-сетка + фильтры/поиск
            ├── NoteReader.tsx     # Полноэкранный ридер с пагинацией и зумом
            └── NoteEditor.tsx     # Создание и редактирование заметок
```

---

## 4. Схема базы данных (PostgreSQL)

```mermaid
erDiagram
    users ||--o{ notes : owns
    users ||--o{ tags : owns
    users ||--o{ note_photos : owns
    notes ||--o{ note_photos : has
    notes ||--o{ note_tags : tagged
    tags ||--o{ note_tags : assigned

    users {
        uuid id PK "UUIDv7"
        bigint telegram_id UK
        varchar username
        varchar first_name
        timestamptz created_at
        timestamptz updated_at
    }

    notes {
        uuid id PK "UUIDv7"
        uuid user_id FK
        varchar title "nullable"
        text content "nullable"
        varchar status "active | archived | trashed"
        boolean is_pinned
        timestamptz pinned_at "nullable"
        timestamptz trashed_at "nullable"
        tsvector search_vector "GENERATED STORED"
        timestamptz created_at
        timestamptz updated_at
    }

    tags {
        uuid id PK "UUIDv7"
        uuid user_id FK
        varchar name
        varchar color "#hex"
        timestamptz created_at
    }

    note_tags {
        uuid note_id PK,FK
        uuid tag_id PK,FK
    }

    note_photos {
        uuid id PK "UUIDv7"
        uuid note_id FK
        uuid user_id FK "денормализация для анти-IDOR"
        smallint position
        text local_path
        text thumb_path
        text telegram_file_id "nullable"
        text telegram_file_unique_id "nullable"
        int width
        int height
        int size_bytes
        varchar mime_type
        timestamptz created_at
    }

    bot_fsm_states {
        bigint chat_id PK
        bigint user_id PK
        varchar state "nullable"
        jsonb data
        timestamptz updated_at
    }
```

### Ключевые ограничения и индексы
- `tags`: уникальный функциональный индекс `UNIQUE (user_id, LOWER(name))` — исключает дубли тегов в разном регистре внутри одного аккаунта, при полной независимости между пользователями.
- `notes`:
  - `CHECK (status IN ('active', 'archived', 'trashed'))`.
  - Составной индекс `(user_id, status, is_pinned DESC, pinned_at DESC, created_at DESC)` — мгновенная выборка ленты по датам с закреплёнными сверху.
  - `search_vector` (`GENERATED ALWAYS AS (setweight(to_tsvector('russian', coalesce(title, '')), 'A') || setweight(to_tsvector('russian', coalesce(content, '')), 'B')) STORED`) + **GIN-индекс**.
  - **GIN-индексы `gin_trgm_ops`** на `title` и `content` (через стандартное расширение `CREATE EXTENSION IF NOT EXISTS pg_trgm`).
- `note_photos`: индекс `(note_id, position)` для строгого порядка фото в пагинации и `(id, user_id)` для быстрой проверки прав при отдаче медиафайлов.
- `note_tags`: составной PK `(note_id, tag_id)` + обратный индекс `(tag_id, note_id)` для быстрой фильтрации по тегам (ИЛИ).

---

## 5. Раскрытие «чёрного ящика»: как работает каждый узел

### 5.1. Авторизация Telegram Mini App (`initData`)
1. При открытии Mini App Telegram передаёт во фронтенд подписанную строку `window.Telegram.WebApp.initData`.
2. Фронтенд в каждом API-запросе добавляет заголовок `Authorization: tma <initData>`.
3. FastAPI dependency `get_current_user` на **каждом** защищённом маршруте:
   - Разбирает query-string, извлекает `hash` и формирует `data_check_string` из остальных параметров, отсортированных по ключу (`key=value\n...`).
   - Вычисляет `secret_key = HMAC_SHA256(key="WebAppData", msg=BOT_TOKEN)`.
   - Вычисляет ожидаемый `calculated_hash = HMAC_SHA256(key=secret_key, msg=data_check_string).hex()`.
   - Сравнивает через `hmac.compare_digest` (защита от timing-атак).
   - Проверяет срок жизни `auth_date` (TTL по умолчанию 24 часа, задаётся в `.env`) — защита от replay-атак старым токеном.
   - Извлекает `user.id` (`telegram_id`), находит или создаёт запись в `users` и передаёт в роут доверенный объект `User`.

### 5.2. Защита от IDOR (5 уровней обороны)
1. **Контракт репозиториев:** ни один метод чтения/изменения/удаления заметки, тега или фото не вызывается без `user_id`. Каждый SQL-запрос содержит `WHERE id = :id AND user_id = :user_id`.
2. **Маскировка существования (404 вместо 403):** при попытке обратиться к чужому ID API всегда возвращает `404 Not Found` — невозможно определить, существует ли чужая запись.
3. **UUIDv7:** идентификаторы непредсказуемы и не перебираются инкрементом `1, 2, 3...`.
4. **Проверка владения связанными объектами:** при привязке `tag_ids` к заметке проверяется, что **все** переданные теги принадлежат `current_user.id`. Чужой тег привязать невозможно.
5. **Защита фотографий (Signed Media URLs):**
   - Тег `<img src="...">` в браузере не может отправлять кастомный заголовок `Authorization`, поэтому раздавать `data/media/` как обычную открытую статику нельзя (это дыра IDOR).
   - Когда авторизованный пользователь получает заметку из API, сервер генерирует для каждого фото временную подписанную ссылку:
     `/api/v1/media/{photo_id}/thumb?uid={user_id}&exp={unix_ts}&sig={hmac}` (и `/full`).
   - `sig = HMAC_SHA256(MEDIA_SIGNING_SECRET, f"{photo_id}:{variant}:{user_id}:{exp}")`, TTL ~20 минут.
   - Маршрут `/api/v1/media/{photo_id}/{variant}` проверяет: валидность подписи (`compare_digest`) → не истёк ли `exp` → существует ли `note_photos(id=photo_id, user_id=uid)` → не выходит ли путь файла за пределы `MEDIA_ROOT` (`Path.resolve()`, защита от Path Traversal).
   - Отдаёт файл с заголовками `Cache-Control: private, max-age=900` и `X-Content-Type-Options: nosniff`.

### 5.3. Гибридное хранилище фото (Диск + `file_id`)
- **Путь на диске:** `data/media/{user_id}/{note_id}/{photo_id}_full.webp` и `{photo_id}_thumb.webp`.
- **Обработка через Pillow (в `asyncio.to_thread`, чтобы не блокировать event loop):**
  - Проверка реального изображения по содержимому (а не по расширению), ограничение размера файла (до 15 МБ) и лимит пикселей (`Image.MAX_IMAGE_PIXELS` — защита от decompression bomb).
  - `ImageOps.exif_transpose()` — правильный поворот фото с телефонов + автоматическая очистка EXIF/GPS-метаданных при пересохранении.
  - `full.webp`: ограничение по длинной стороне до `1920px`, качество ~85%.
  - `thumb.webp`: ширина `480px`, качество ~78% (лёгкие 15–40 КБ для мгновенной ленты).
  - Итоговые `width` и `height` сохраняются в `note_photos`, чтобы Masonry-сетка резервировала точную высоту карточек до загрузки картинок.
- **Гибридная логика:**
  - Фото из **бота** сохраняет на диск `full` + `thumb` **и** записывает `telegram_file_id` + `telegram_file_unique_id` (резервная ссылка в Telegram).
  - Фото из **Mini App** сохраняется на диск `full` + `thumb` (`telegram_file_id = NULL`).
- **Удаление файлов:** перенос заметки в **корзину** файлы на диске не трогает (чтобы заметку можно было восстановить целиком). Физическое удаление с диска происходит только при окончательном удалении заметки или явном удалении фото в редакторе — и строго **после** коммита транзакции в PostgreSQL.

### 5.4. Склейка фото-альбомов (`media_group_id`) без гонок
- Telegram отправляет альбом из N фото как N отдельных `Message`-апдейтов с одинаковым `media_group_id`, причём подпись (`caption`) есть только у одного из них.
- **`AlbumMiddleware`** в `aiogram 3`:
  - Одиночные сообщения без `media_group_id` пропускает немедленно.
  - Сообщения с `media_group_id` буферизует в памяти процесса по ключу `(chat_id, media_group_id)` под `asyncio.Lock`.
  - Использует debounce-паузу (`~0.7` сек после последнего пришедшего кадра, но не дольше `2.0` сек суммарно), после чего **один раз** передаёт в хендлер `album: list[Message]`, отсортированный по `message_id`.
  - Хендлер берёт первый непустой `caption` и все фото в исходном порядке — ровно одна заметка без дублей.

### 5.5. Сосуществование двух режимов бота и Postgres FSM
- **`PostgresFSMStorage`** реализует интерфейс `BaseStorage` из `aiogram 3` поверх таблицы `bot_fsm_states` — Redis и Docker не нужны, черновики переживают перезапуск бота.
- **Режим 1 — Пошаговый FSM («➕ Создать заметку»):**
  `waiting_photos` → `waiting_title` → `waiting_content` → `choosing_tags` (с подсостоянием `creating_tag`).
  - На каждом шаге доступны «Пропустить» и «❌ Отмена».
  - На шаге фото можно отправить 1 фото, альбом или несколько сообщений подряд (копится список `file_id` в `state.data`), затем нажать «Далее →».
  - На шаге тегов — мультивыбор inline-кнопками (`✓`), кнопка «+ Новый тег» (ввод названия в чат → автовыбор цвета → тег сразу выбран) и «💾 Сохранить».
  - Заметка не сохранится полностью пустой (нужно хотя бы одно из: фото, название или описание).
- **Режим 2 — Быстрый приём (вне FSM, `StateFilter(None)`):**
  - Пользователь просто кидает 1 фото или альбом (с подписью или без).
  - Бот **сразу** создаёт заметку (`title = NULL`, `content = caption`, `status = active`, фото сохранены на диск и с `file_id`) — данные не пропадут, даже если пользователь не нажмёт кнопки.
  - В ответ присылает компактное сообщение с inline-выбором тегов для этой заметки + кнопку «+ Создать тег» (краткое состояние `QuickTagState.waiting_tag_name` с привязкой к `note_id` → ввод названия текстом → тег создаётся и сразу вешается на заметку) + «Готово».

### 5.6. Гибридный полнотекстовый поиск + фильтрация по тегам (ИЛИ)
- Фильтр по тегам (если выбраны `tag_ids`): `EXISTS (SELECT 1 FROM note_tags nt WHERE nt.note_id = notes.id AND nt.tag_id = ANY(:tag_ids))` — возвращает заметку, если есть **любой** из выбранных тегов.
- Поиск по запросу `q`:
  `(notes.search_vector @@ websearch_to_tsquery('russian', :q) OR notes.title ILIKE '%' || :q || '%' OR notes.content ILIKE '%' || :q || '%')`.
  - `tsvector` находит разные формы слов («заметка» ↔ «заметками»).
  - `pg_trgm` ускоряет `ILIKE` по подстроке («отч» → «отчёт»).
- Сортировка ленты: `is_pinned DESC, pinned_at DESC NULLS LAST, created_at DESC` (или `ASC` при выборе «сначала старые»); при активном поиске учитывается релевантность (`ts_rank`).

### 5.7. Тёплая «бумажная» дизайн-система и UI Mini App
- **Цветовая палитра:**
  - Фон листа: `#F7F3EB` (пергамент), поверхность карточек: `#FFFDF9` (слоновая кость), вторичный фон/чипсы: `#EFE8DC`, тонкие границы: `#E3D9C8`.
  - Текст: основной `#2A2520`, вторичный `#73685C`.
  - Акценты: терракота `#B85D3B`, шалфей `#5B7A68`, охра `#C68B3C`.
  - Пресет из 8 приглушённых «акварельных» цветов для тегов.
- **Типографика:** выразительная антиква (Serif) для заголовков заметок и дат-разделителей + чистый гротеск (Sans) для основного текста.
- **Экраны и фичи:**
  - Переключатель **Таймлайн** (группировка по датам) ↔ **Masonry-сетка** (2 колонки с учётом реальных пропорций фото).
  - Вкладки разделов: **Заметки / Архив / Корзина**.
  - **Полноэкранный ридер:** свайп-галерея, пагинация (`2 / 5` + полоса миниатюр/точек), полноэкранный зум по тапу (Lightbox), кнопки «Закрепить», «Редактировать», «В архив», «В корзину / Восстановить / Удалить навсегда».
  - Интеграция с `Telegram.WebApp` (`BackButton`, `HapticFeedback`, `setHeaderColor('#F7F3EB')`).

---

## 6. Правила процесса разработки

1. **1 этап = 1 законченный сценарий** (не пишем «все экраны/хендлеры сразу»).
2. **Лимит на этап — не более 3–5 созданных/изменённых файлов.**
3. **После завершения каждого этапа — обязательная остановка и ожидание подтверждения** от владельца проекта после ручной проверки.
4. **Никакого несогласованного рефакторинга соседних файлов** вне рамок текущего этапа.

---

## 7. Поэтапный план реализации (14 этапов)

### Этап 1. Каркас проекта, конфигурация и подключение к PostgreSQL
- **Цель:** настроенное Python-окружение без Docker, валидация `.env`, рабочий async-коннект к локальной PostgreSQL.
- **Файлы (5):**
  1. `backend/pyproject.toml`
  2. `.env.example`
  3. `.gitignore`
  4. `backend/app/config.py`
  5. `backend/app/db/session.py`
- **Как проверить руками:**
  1. Установить зависимости в `.venv`, заполнить `.env` своими `DATABASE_URL` и `BOT_TOKEN`.
  2. Выполнить короткую команду проверки подключения к PostgreSQL — убедиться, что `SELECT 1` проходит без ошибок.

### Этап 2. Схема БД и первичная миграция Alembic (UUIDv7, `tsvector` + `pg_trgm`)
- **Цель:** все 6 таблиц, ограничения, расширение `pg_trgm`, генерируемый `search_vector` и GIN-индексы развёрнуты в PostgreSQL.
- **Файлы (5):**
  1. `backend/app/db/base.py`
  2. `backend/app/db/models.py`
  3. `backend/alembic.ini`
  4. `backend/migrations/env.py`
  5. `backend/migrations/versions/0001_initial_schema.py`
- **Как проверить руками:**
  1. Запустить `alembic upgrade head` в папке `backend/`.
  2. Проверить через `psql` список таблиц (`\dt`) и структуру `notes` (`\d notes`) — должны быть 6 таблиц, `search_vector` и GIN-индексы.

### Этап 3. Живой бот: `/start`, регистрация пользователя и Postgres FSM Storage
- **Цель:** бот запускается, регистрирует пользователя в `users`, отдаёт главное меню с кнопками «➕ Создать заметку» и «📓 Открыть заметки» (Mini App), FSM работает поверх PostgreSQL.
- **Файлы (5):**
  1. `backend/app/repositories/users.py`
  2. `backend/app/bot/fsm_storage.py`
  3. `backend/app/bot/keyboards/main.py`
  4. `backend/app/bot/handlers/start.py`
  5. `backend/run_bot.py`
- **Как проверить руками:**
  1. Запустить `python backend/run_bot.py` и отправить `/start` боту в Telegram — получить приветствие и главное меню.
  2. Проверить в `psql` (`SELECT * FROM users;`), что твой `telegram_id` сохранился.

### Этап 4. Теги пользователя и гибридное хранилище фото (Pillow + HMAC-подписи)
- **Цель:** сервис тегов (уникальность по `user_id`, тёплая палитра цветов) и сервис обработки/сохранения фото на диск (`full.webp` + `thumb.webp`, очистка EXIF, подпись и валидация URL).
- **Файлы (4):**
  1. `backend/app/repositories/tags.py`
  2. `backend/app/services/tags.py`
  3. `backend/app/storage/media_storage.py`
  4. `backend/app/services/media.py`
- **Как проверить руками:**
  1. Прогнать мини-проверку создания тега (включая дубль «Работа» / «работа») — дубль корректно переиспользуется или отклоняется.
  2. Прогнать любое тестовое фото через `MediaStorage` — убедиться, что в `data/media/...` создались `full.webp` и `thumb.webp`, а подпись URL проходит валидацию и ломается при изменении любого символа.

### Этап 5. Ядро заметок + автотесты на поиск, фильтры и IDOR
- **Цель:** полный слой работы с заметками (создание, чтение, редактирование, сортировка по датам, фильтр по тегам ИЛИ, гибридный поиск `tsvector + pg_trgm`, pin, архив, корзина, восстановление, полное удаление) и автотесты безопасности.
- **Файлы (4):**
  1. `backend/app/repositories/notes.py`
  2. `backend/app/services/notes.py`
  3. `backend/tests/conftest.py`
  4. `backend/tests/test_notes_and_idor.py`
- **Как проверить руками:**
  1. Запустить `pytest backend/tests/test_notes_and_idor.py` — все тесты должны быть зелёными.
  2. Убедиться по тестам, что пользователь B не видит и не может изменить заметки/теги пользователя A, а поиск находит и по падежам, и по части слова.

### Этап 6. Сценарий бота #1: быстрый приём фото/альбома + inline-выбор и создание тегов
- **Цель:** пользователь без нажатия кнопок кидает 1 фото или альбом (с подписью или без) → `AlbumMiddleware` склеивает альбом → создаётся заметка без названия → бот присылает inline-кнопки тегов + «+ Создать тег» (ввод текстом в чат) + «Готово».
- **Файлы (5):**
  1. `backend/app/bot/middlewares/album.py`
  2. `backend/app/bot/states.py`
  3. `backend/app/bot/keyboards/tags.py`
  4. `backend/app/bot/handlers/quick_capture.py`
  5. `backend/run_bot.py` *(подключение middleware и роутера)*
- **Как проверить руками:**
  1. Кинуть боту альбом из 3–4 фото с подписью — бот должен ответить **одним** сообщением и создать ровно **1** заметку с 3–4 фото на диске и в БД (`title IS NULL`).
  2. Нажать «+ Создать тег», отправить в чат название тега — тег создастся, пометится `✓` в клавиатуре и привяжется к заметке.

### Этап 7. Сценарий бота #2: пошаговое создание заметки через FSM
- **Цель:** кнопка «➕ Создать заметку» запускает пошаговый FSM: фото (1 / альбом / пропустить) → название (текст / пропустить) → описание (текст / пропустить) → inline-выбор тегов (с «+ Создать тег») → сохранение; кнопка «❌ Отмена» на любом шаге.
- **Файлы (3):**
  1. `backend/app/bot/keyboards/fsm.py`
  2. `backend/app/bot/handlers/create_fsm.py`
  3. `backend/run_bot.py` *(подключение роутера FSM)*
- **Как проверить руками:**
  1. В боте нажать «➕ Создать заметку» и пройти полный путь с фото, названием, описанием и 2 тегами — проверить сохранённую заметку в БД.
  2. Начать создание заметки, дойти до шага «Название», **перезапустить `run_bot.py`**, дописать название (проверка Postgres FSM) и отдельно проверить кнопку «❌ Отмена».

### Этап 8. FastAPI сервер: авторизация Telegram `initData` и защищённая раздача фото
- **Цель:** поднять процесс API (`127.0.0.1:8000`), реализовать криптографическую проверку `initData`, `/api/v1/health`, `/api/v1/me` и защищённую раздачу `thumb`/`full` фото по подписанным URL.
- **Файлы (5):**
  1. `backend/app/api/auth.py`
  2. `backend/app/api/deps.py`
  3. `backend/app/api/routes/media.py`
  4. `backend/app/api/app.py`
  5. `backend/run_api.py`
- **Как проверить руками:**
  1. Запустить `python backend/run_api.py` и `cloudflared tunnel --url http://127.0.0.1:8000`, открыть `https://<tunnel>/api/v1/health` в браузере.
  2. Запросить `/api/v1/me` без заголовка `initData` (ожидаем `401`) и `/api/v1/media/<id>/thumb` с битой подписью (ожидаем `403`).

### Этап 9. REST API для Mini App: заметки, теги, поиск, фото, pin, архив и корзина
- **Цель:** все HTTP-эндпоинты для полноценной работы Mini App (CRUD заметок и тегов, загрузка/удаление/переупорядочивание фото, поиск, фильтрация по тегам ИЛИ, сортировка по датам, pin/archive/trash/restore/purge).
- **Файлы (5):**
  1. `backend/app/api/schemas/tags.py`
  2. `backend/app/api/schemas/notes.py`
  3. `backend/app/api/routes/tags.py`
  4. `backend/app/api/routes/notes.py`
  5. `backend/app/api/app.py` *(подключение роутеров)*
- **Как проверить руками:**
  1. Открыть `http://127.0.0.1:8000/docs` и убедиться, что все эндпоинты с корректными схемами доступны.
  2. Проверить через `curl`/Swagger, что все эндпоинты без валидного `initData` отдают `401`.

### Этап 10. Каркас Mini App (React + TS + Vite), «бумажная» палитра и подключение в Telegram
- **Цель:** инициализация фронтенда, тёплая бумажная дизайн-система, типизированный API-клиент с `Telegram.WebApp.initData`, раздача `frontend/dist/` из FastAPI.
- **Файлы (5):**
  1. `frontend/package.json`
  2. `frontend/vite.config.ts`
  3. `frontend/index.html`
  4. `frontend/src/styles/paper.css`
  5. `frontend/src/api/client.ts`
- **Как проверить руками:**
  1. Выполнить `npm install` и `npm run build` в `frontend/`.
  2. Прописать URL от `cloudflared` в `WEBAPP_URL`, нажать кнопку «📓 Открыть заметки» в боте — Mini App откроется в Telegram в тёплой бумажной палитре и успешно подтвердит твой профиль через `/api/v1/me`.

### Этап 11. Главная лента Mini App: Таймлайн / Masonry-сетка, фильтры тегов, сортировка и поиск
- **Цель:** полноценный главный экран — переключение видов (Таймлайн по датам ↔ Masonry-сетка), сортировка по дате, мультивыбор цветных тегов (ИЛИ), живой полнотекстовый поиск с подсветкой слова, вкладки «Заметки / Архив / Корзина», закреплённые сверху.
- **Файлы (5):**
  1. `frontend/src/types/models.ts`
  2. `frontend/src/components/NoteCard.tsx`
  3. `frontend/src/components/FilterBar.tsx`
  4. `frontend/src/features/NotesFeed.tsx`
  5. `frontend/src/App.tsx`
- **Как проверить руками:**
  1. Открыть Mini App в Telegram — увидеть заметки, созданные ранее через бота; переключить вид «Таймлайн ↔ Сетка» и порядок дат.
  2. Выбрать 2 тега (проверить логику ИЛИ) и ввести слово в поиск — убедиться, что нужные заметки находятся и слово подсвечивается.

### Этап 12. Полноэкранный ридер заметки: свайп-галерея, пагинация (`2 / 5` + миниатюры) и зум
- **Цель:** клик по карточке открывает полноэкранный «бумажный» ридер: свайп по фото, счётчик `2 / 5`, интерактивная полоса миниатюр/точек, зум по тапу (Lightbox), нативная кнопка `BackButton` Telegram, быстрые действия (Закрепить, В архив, В корзину / Восстановить / Удалить).
- **Файлы (4):**
  1. `frontend/src/components/PhotoGallery.tsx`
  2. `frontend/src/components/PhotoLightbox.tsx`
  3. `frontend/src/features/NoteReader.tsx`
  4. `frontend/src/App.tsx` *(интеграция ридера и `BackButton`)*
- **Как проверить руками:**
  1. Открыть в Mini App заметку с 4–5 фото из бота — посвайпать, покликать миниатюры, открыть зум по тапу.
  2. Проверить кнопки «Закрепить», «В архив», «В корзину» и восстановление из корзины (фото после восстановления должны открываться без ошибок).

### Этап 13. Создание и редактирование заметок и тегов прямо в Mini App
- **Цель:** создание заметок с загрузкой нескольких фото с телефона в Mini App, редактирование текста/названия/тегов, удаление и изменение порядка фото, менеджер тегов (создание, переименование, выбор цвета из тёплой палитры, удаление).
- **Файлы (5):**
  1. `frontend/src/components/TagManagerModal.tsx`
  2. `frontend/src/components/PhotoEditorStrip.tsx`
  3. `frontend/src/features/NoteEditor.tsx`
  4. `frontend/src/features/NotesFeed.tsx` *(кнопка создания и вызов менеджера тегов)*
  5. `frontend/src/App.tsx` *(подключение редактора)*
- **Как проверить руками:**
  1. Создать заметку с 3 фото и тегами прямо внутри Mini App, поменять порядок фото и проверить в ридере.
  2. Открыть заметку, созданную ранее через бота, дописать ей название, сменить тег и удалить одно фото — убедиться, что всё сохранилось.

### Этап 14. Автотесты безопасности API (IDOR), скрипты запуска и финальная полировка
- **Цель:** сквозные тесты безопасности HTTP-слоя (IDOR на заметки/теги/медиа, поддельный/просроченный `initData`, чужие `tag_ids`), скрипт удобного запуска без Docker, краткий `README.md` и финальные визуальные штрихи UI.
- **Файлы (4):**
  1. `backend/tests/test_api_security.py`
  2. `scripts/start_dev.ps1`
  3. `README.md`
  4. `frontend/src/styles/paper.css` *(финальная полировка пустых состояний и адаптивности)*
- **Как проверить руками:**
  1. Прогнать весь `pytest` — все тесты (включая IDOR и подпись `initData`/медиа) зелёные.
  2. Запустить проект через `scripts/start_dev.ps1` + `cloudflared` и проверить с двух разных Telegram-аккаунтов, что данные, теги и фото полностью изолированы.
