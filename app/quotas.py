"""Суточные лимиты чатбота. Запись всегда использует транзакцию вызывающего кода."""
from datetime import date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import DailyGuestUsage, DailyMessageUsage, UserPSQL
from app.schemas import UserRole


GUEST_DAILY_MESSAGE_LIMIT = 5
GUEST_TOTAL_DAILY_MESSAGE_LIMIT = 20
MOSCOW = ZoneInfo("Europe/Moscow")


class Usage(BaseModel):
    daily_limit: int | None # Персональный дневной лимит
    used: int | None # Сколько сообщений пользователь уже отправил
    remaining: int | None # Сколько сообщений он ещё может отправить
    guest_pool_available: bool | None # Остались ли сообщения в общей гостевой квоте
    reset_at: datetime | None # Когда обновится квота


class GuestSummary(BaseModel):
    usage_date: date
    daily_limit: int
    used: int
    remaining: int
    reset_at: datetime


def today() -> date:
    return datetime.now(MOSCOW).date()


# Когда наступят следующие сутки
def next_reset(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time.min, tzinfo=MOSCOW)


async def current_role(db: AsyncSession, user_id: UUID) -> UserRole:
    # FOR SHARE синхронизирует запрос со сменой роли и удалением аккаунта.
    role = await db.scalar(
        select(UserPSQL.role)
        .where(UserPSQL.user_id == user_id)
        .with_for_update(read=True)
    )

    if role is None:
        raise HTTPException(401, "Требуется вход")

    return role


async def _increment(db: AsyncSession, model, key: dict, limit: int) -> bool:
    """Создать счётчик со значением 1 или увеличить, если осталось место."""
    count = model.message_count

    statement = (
        insert(model).values(**key, message_count=1)
        .on_conflict_do_update(
            index_elements=list(key),
            set_={"message_count": count + 1},
            where=count < limit,
        ).returning(count)
    )

    return await db.scalar(statement) is not None


# формирует объект исключения, который будет использоваться при превышении лимита
def exhausted(day: date, *, personal: bool) -> HTTPException:
    reset = next_reset(day)

    return HTTPException(429, detail={
        "code": "DAILY_MESSAGE_LIMIT_EXCEEDED" if personal else "TOTAL_GUEST_LIMIT_EXCEEDED",
        "message": (
            "Вы исчерпали дневной лимит сообщений." if personal
            else "Общий дневной лимит гостевых сообщений исчерпан."
        ),
        "limit": GUEST_DAILY_MESSAGE_LIMIT if personal else GUEST_TOTAL_DAILY_MESSAGE_LIMIT,
        "remaining": 0,
        "reset_at": reset.isoformat(),
    }, headers={"Cache-Control": "no-store"})


# здесь реализована атомарность транзакции — все связанные изменения либо фиксируются вместе, либо вместе отменяются
async def charge_guest(db: AsyncSession, user_id: UUID) -> None:
    day = today()

    if not await _increment(
        db, DailyMessageUsage,
        {"usage_date": day, "user_id": user_id},
        GUEST_DAILY_MESSAGE_LIMIT
    ):
        raise exhausted(day, personal=True)

    if not await _increment(
        db,
        DailyGuestUsage,
        {"usage_date": day},
        GUEST_TOTAL_DAILY_MESSAGE_LIMIT
    ):
        # Исключение откатит и личный счётчик, и запись вопроса.
        raise exhausted(day, personal=False)


async def read_usage(db: AsyncSession, user_id: UUID) -> Usage:
    if await current_role(db, user_id) in (UserRole.ADMIN, UserRole.USER):
        return Usage(
            daily_limit=None,
            used=None,
            remaining=None,
            guest_pool_available=None,
            reset_at=None
        )

    day = today()
    # Оба счётчика читаются одним запросом из одного снимка данных.
    personal = select(DailyMessageUsage.message_count).where(
        DailyMessageUsage.usage_date == day, DailyMessageUsage.user_id == user_id
    )
    pool = select(DailyGuestUsage.message_count).where(DailyGuestUsage.usage_date == day)
    used, total = (await db.execute(select(personal.scalar_subquery(), pool.scalar_subquery()))).one()
    used = used or 0
    available = GUEST_TOTAL_DAILY_MESSAGE_LIMIT - (total or 0)

    return Usage(
        daily_limit=GUEST_DAILY_MESSAGE_LIMIT,
        used=used,
        remaining=max(0, min(GUEST_DAILY_MESSAGE_LIMIT - used, available)),
        guest_pool_available=available > 0, reset_at=next_reset(day)
    )


async def read_total(db: AsyncSession) -> GuestSummary:
    day = today()

    used = await db.scalar(select(DailyGuestUsage.message_count).where(
        DailyGuestUsage.usage_date == day
    )) or 0

    return GuestSummary(
        usage_date=day,
        daily_limit=GUEST_TOTAL_DAILY_MESSAGE_LIMIT,
        used=used, remaining=max(0, GUEST_TOTAL_DAILY_MESSAGE_LIMIT - used),
        reset_at=next_reset(day)
    )
