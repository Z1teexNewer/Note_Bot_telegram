from datetime import timedelta

import pytest
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import NoteStatus, User
from app.services.notes import (
    ForeignTagError,
    NoteFilter,
    NoteNotFoundError,
    NoteService,
    NoteValidationError,
    PhotoInput,
)
from app.services.tags import TagService
from app.storage.media_storage import MediaStorage
from tests.conftest import make_test_image_bytes


async def test_create_note_with_photos_tags_and_metadata(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    tag_service = TagService(db_session)
    note_service = NoteService(db_session, media_storage=media_storage)

    tag_work = await tag_service.create_tag(user_a.id, "Работа")
    tag_ideas = await tag_service.create_tag(user_a.id, "Идеи")
    await db_session.commit()

    note = await note_service.create_note(
        user_a.id,
        title="  Запуск проекта  ",
        content="  Первая заметка с двумя фото  ",
        tag_ids=[tag_work.id, tag_ideas.id],
        photos=[
            PhotoInput(
                raw_bytes=make_test_image_bytes(1200, 800),
                telegram_file_id="tg_file_1",
                telegram_file_unique_id="tg_uniq_1",
            ),
            PhotoInput(
                raw_bytes=make_test_image_bytes(600, 900),
                telegram_file_id="tg_file_2",
                telegram_file_unique_id="tg_uniq_2",
            ),
        ],
    )

    assert note.title == "Запуск проекта"
    assert note.content == "Первая заметка с двумя фото"
    assert note.status == NoteStatus.ACTIVE.value
    assert {t.id for t in note.tags} == {tag_work.id, tag_ideas.id}
    assert len(note.photos) == 2
    assert [p.position for p in note.photos] == [0, 1]
    assert note.photos[0].telegram_file_id == "tg_file_1"
    assert note.photos[1].width == 600 and note.photos[1].height == 900

    for photo in note.photos:
        assert media_storage.resolve_safe_path(photo.local_path).exists()
        assert media_storage.resolve_safe_path(photo.thumb_path).exists()


async def test_quick_capture_without_title_and_reject_empty_note(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    note_service = NoteService(db_session, media_storage=media_storage)

    quick_note = await note_service.create_note(
        user_a.id,
        title=None,
        content="Фото чека без заголовка",
        photos=[PhotoInput(raw_bytes=make_test_image_bytes())],
    )
    assert quick_note.title is None
    assert quick_note.content == "Фото чека без заголовка"
    assert len(quick_note.photos) == 1

    with pytest.raises(NoteValidationError):
        await note_service.create_note(
            user_a.id,
            title="   ",
            content="  \n\t ",
            photos=[],
        )


async def test_sorting_by_date_and_pinned_always_on_top(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    note_service = NoteService(db_session, media_storage=media_storage)

    n1 = await note_service.create_note(user_a.id, title="Первая (старая)")
    n2 = await note_service.create_note(user_a.id, title="Вторая (средняя)")
    n3 = await note_service.create_note(user_a.id, title="Третья (новая)")

    # Разводим created_at, чтобы порядок дат был детерминированным
    base_time = n1.created_at
    n1.created_at = base_time - timedelta(hours=2)
    n2.created_at = base_time - timedelta(hours=1)
    n3.created_at = base_time
    await db_session.commit()

    desc_notes = await note_service.list_notes(
        user_a.id, NoteFilter(sort_order="desc")
    )
    assert [n.id for n in desc_notes] == [n3.id, n2.id, n1.id]

    asc_notes = await note_service.list_notes(
        user_a.id, NoteFilter(sort_order="asc")
    )
    assert [n.id for n in asc_notes] == [n1.id, n2.id, n3.id]

    # Закрепляем самую старую заметку — она должна подняться на 1-е место при любой сортировке
    await note_service.set_pinned(user_a.id, n1.id, True)

    pinned_desc = await note_service.list_notes(
        user_a.id, NoteFilter(sort_order="desc")
    )
    assert [n.id for n in pinned_desc] == [n1.id, n3.id, n2.id]


async def test_tag_filtering_uses_or_logic_without_duplicates(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    tag_service = TagService(db_session)
    note_service = NoteService(db_session, media_storage=media_storage)

    t_work = await tag_service.create_tag(user_a.id, "Работа")
    t_home = await tag_service.create_tag(user_a.id, "Дом")
    t_books = await tag_service.create_tag(user_a.id, "Книги")
    await db_session.commit()

    n_work = await note_service.create_note(
        user_a.id, title="Только работа", tag_ids=[t_work.id]
    )
    n_both = await note_service.create_note(
        user_a.id, title="И работа и дом", tag_ids=[t_work.id, t_home.id]
    )
    n_books = await note_service.create_note(
        user_a.id, title="Только книги", tag_ids=[t_books.id]
    )

    filtered = await note_service.list_notes(
        user_a.id, NoteFilter(tag_ids=[t_work.id, t_home.id])
    )
    ids = [n.id for n in filtered]
    assert len(ids) == 2
    assert set(ids) == {n_work.id, n_both.id}
    assert n_books.id not in ids


async def test_hybrid_search_morphology_and_substring(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    note_service = NoteService(db_session, media_storage=media_storage)

    n_report = await note_service.create_note(
        user_a.id,
        title="Квартальный отчёт",
        content="Собрать графики продаж до пятницы",
    )
    n_coffee = await note_service.create_note(
        user_a.id,
        title="Покупки",
        content="Купить вкусные апельсины и кофейные зёрна",
    )
    n_trashed = await note_service.create_note(
        user_a.id,
        title="Старый отчёт",
        content="Удалённый черновик",
    )
    await note_service.trash_note(user_a.id, n_trashed.id)

    # Поиск по части слова (pg_trgm / ILIKE)
    by_prefix = await note_service.list_notes(user_a.id, NoteFilter(query="отч"))
    assert [n.id for n in by_prefix] == [n_report.id]

    # Поиск по другой словоформе русского языка (tsvector russian)
    by_lemma = await note_service.list_notes(user_a.id, NoteFilter(query="апельсин"))
    assert [n.id for n in by_lemma] == [n_coffee.id]

    # В корзине поиск находит удалённую заметку, если явно запрошен статус TRASHED
    in_trash = await note_service.list_notes(
        user_a.id, NoteFilter(status=NoteStatus.TRASHED, query="отч")
    )
    assert [n.id for n in in_trash] == [n_trashed.id]


async def test_edit_photos_reorder_remove_and_toggle_tag(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    tag_service = TagService(db_session)
    note_service = NoteService(db_session, media_storage=media_storage)

    tag = await tag_service.create_tag(user_a.id, "Путешествия")
    await db_session.commit()

    note = await note_service.create_note(
        user_a.id,
        content="Три кадра",
        photos=[
            PhotoInput(raw_bytes=make_test_image_bytes(400, 400, (10, 10, 10))),
            PhotoInput(raw_bytes=make_test_image_bytes(400, 400, (20, 20, 20))),
            PhotoInput(raw_bytes=make_test_image_bytes(400, 400, (30, 30, 30))),
        ],
    )
    p0, p1, p2 = note.photos

    # Переставляем фото: [p2, p0, p1]
    reordered = await note_service.reorder_photos(
        user_a.id, note.id, [p2.id, p0.id, p1.id]
    )
    assert [p.id for p in reordered.photos] == [p2.id, p0.id, p1.id]
    assert [p.position for p in reordered.photos] == [0, 1, 2]

    # Удаляем среднее фото p0 -> файл удаляется с диска, позиции становятся [0, 1]
    p0_full = media_storage.resolve_safe_path(p0.local_path)
    p0_thumb = media_storage.resolve_safe_path(p0.thumb_path)
    after_remove = await note_service.remove_photo(user_a.id, note.id, p0.id)
    assert [p.id for p in after_remove.photos] == [p2.id, p1.id]
    assert [p.position for p in after_remove.photos] == [0, 1]
    assert not p0_full.exists()
    assert not p0_thumb.exists()

    # Toggle tag: привязать -> отвязать
    note_with_tag, attached = await note_service.toggle_tag(user_a.id, note.id, tag.id)
    assert attached is True
    assert [t.id for t in note_with_tag.tags] == [tag.id]

    note_without_tag, attached_again = await note_service.toggle_tag(
        user_a.id, note.id, tag.id
    )
    assert attached_again is False
    assert note_without_tag.tags == []


async def test_lifecycle_archive_trash_restore_and_purge_files(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
) -> None:
    note_service = NoteService(db_session, media_storage=media_storage)

    note = await note_service.create_note(
        user_a.id,
        title="Важный документ",
        photos=[PhotoInput(raw_bytes=make_test_image_bytes())],
    )
    full_path = media_storage.resolve_safe_path(note.photos[0].local_path)
    thumb_path = media_storage.resolve_safe_path(note.photos[0].thumb_path)

    await note_service.set_pinned(user_a.id, note.id, True)

    # Архивация снимает pin
    archived = await note_service.archive_note(user_a.id, note.id)
    assert archived.status == NoteStatus.ARCHIVED.value
    assert archived.is_pinned is False
    assert archived.pinned_at is None

    # Нельзя закрепить архивную заметку
    with pytest.raises(NoteValidationError):
        await note_service.set_pinned(user_a.id, note.id, True)

    # Корзина ставит trashed_at, НО сохраняет фото на диске
    trashed = await note_service.trash_note(user_a.id, note.id)
    assert trashed.status == NoteStatus.TRASHED.value
    assert trashed.trashed_at is not None
    assert full_path.exists() and thumb_path.exists()

    # Восстановление возвращает в active
    restored = await note_service.restore_note(user_a.id, note.id)
    assert restored.status == NoteStatus.ACTIVE.value
    assert restored.trashed_at is None
    assert full_path.exists() and thumb_path.exists()

    # Полное удаление (purge) удаляет и запись в БД, и файлы с диска
    await note_service.purge_note(user_a.id, note.id)
    with pytest.raises(NoteNotFoundError):
        await note_service.get_note(user_a.id, note.id)
    assert not full_path.exists()
    assert not thumb_path.exists()


async def test_idor_isolation_between_users(
    db_session: AsyncSession,
    media_storage: MediaStorage,
    user_a: User,
    user_b: User,
) -> None:
    tag_service = TagService(db_session)
    note_service = NoteService(db_session, media_storage=media_storage)

    tag_a = await tag_service.create_tag(user_a.id, "Секретный тег А")
    await db_session.commit()

    note_a = await note_service.create_note(
        user_a.id,
        title="Секретная заметка Алисы",
        content="Конфиденциальный текст 12345",
        tag_ids=[tag_a.id],
        photos=[PhotoInput(raw_bytes=make_test_image_bytes())],
    )
    photo_a = note_a.photos[0]
    full_path_a = media_storage.resolve_safe_path(photo_a.local_path)

    # Б не видит заметку А ни напрямую, ни в списке, ни в поиске
    with pytest.raises(NoteNotFoundError):
        await note_service.get_note(user_b.id, note_a.id)
    assert await note_service.list_notes(user_b.id) == []
    assert (
        await note_service.list_notes(user_b.id, NoteFilter(query="Конфиденциальный"))
        == []
    )

    # Б не может изменить, закрепить, архивировать, удалить или purge заметку А
    with pytest.raises(NoteNotFoundError):
        await note_service.update_note(user_b.id, note_a.id, title="Взлом")
    with pytest.raises(NoteNotFoundError):
        await note_service.set_pinned(user_b.id, note_a.id, True)
    with pytest.raises(NoteNotFoundError):
        await note_service.archive_note(user_b.id, note_a.id)
    with pytest.raises(NoteNotFoundError):
        await note_service.trash_note(user_b.id, note_a.id)
    with pytest.raises(NoteNotFoundError):
        await note_service.purge_note(user_b.id, note_a.id)
    with pytest.raises(NoteNotFoundError):
        await note_service.remove_photo(user_b.id, note_a.id, photo_a.id)

    # Б не может привязать чужой тег А к своей заметке
    with pytest.raises(ForeignTagError):
        await note_service.create_note(
            user_b.id,
            title="Заметка Боба",
            tag_ids=[tag_a.id],
        )

    # Файл и сама заметка А остались полностью нетронутыми
    still_intact = await note_service.get_note(user_a.id, note_a.id)
    assert still_intact.title == "Секретная заметка Алисы"
    assert full_path_a.exists()
