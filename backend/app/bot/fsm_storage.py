from collections.abc import Mapping
from typing import Any

from aiogram.fsm.state import State
from aiogram.fsm.storage.base import BaseStorage, StateType, StorageKey
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.base import utc_now
from app.db.models import BotFSMState


class PostgresFSMStorage(BaseStorage):
    """Persistent aiogram 3 FSM storage backed by PostgreSQL (bot_fsm_states)."""

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._session_factory = session_factory

    @staticmethod
    def _resolve_state(state: StateType) -> str | None:
        if isinstance(state, State):
            return state.state
        return state

    async def set_state(self, key: StorageKey, state: StateType = None) -> None:
        resolved = self._resolve_state(state)
        now = utc_now()
        stmt = (
            pg_insert(BotFSMState)
            .values(
                chat_id=key.chat_id,
                user_id=key.user_id,
                state=resolved,
                data={},
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[BotFSMState.chat_id, BotFSMState.user_id],
                set_={
                    "state": resolved,
                    "updated_at": now,
                },
            )
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    async def get_state(self, key: StorageKey) -> str | None:
        stmt = select(BotFSMState.state).where(
            BotFSMState.chat_id == key.chat_id,
            BotFSMState.user_id == key.user_id,
        )
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            return result.scalar_one_or_none()

    async def set_data(self, key: StorageKey, data: Mapping[str, Any]) -> None:
        payload = dict(data)
        now = utc_now()
        stmt = (
            pg_insert(BotFSMState)
            .values(
                chat_id=key.chat_id,
                user_id=key.user_id,
                state=None,
                data=payload,
                updated_at=now,
            )
            .on_conflict_do_update(
                index_elements=[BotFSMState.chat_id, BotFSMState.user_id],
                set_={
                    "data": payload,
                    "updated_at": now,
                },
            )
        )
        async with self._session_factory() as session:
            await session.execute(stmt)
            await session.commit()

    async def get_data(self, key: StorageKey) -> dict[str, Any]:
        stmt = select(BotFSMState.data).where(
            BotFSMState.chat_id == key.chat_id,
            BotFSMState.user_id == key.user_id,
        )
        async with self._session_factory() as session:
            result = await session.execute(stmt)
            data = result.scalar_one_or_none()
            return dict(data) if data else {}

    async def close(self) -> None:
        return None
