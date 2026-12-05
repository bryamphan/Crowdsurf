"""Playback: what's playing, what has played, and moving on to the next song.

A queue item's status goes queued -> playing -> played (or removed). At most one item
per room is "playing" at a time. played_at is when the song started playing.
"""

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.pagination import DEFAULT_LIMIT
from app.models import QueueItem, Room
from app.services.rooms import ensure_open

# QueueItem.track and .added_by aren't loaded unless you ask (lazy="raise"). Add this to
# every query whose results get returned by the API.
WITH_DETAILS = (selectinload(QueueItem.track), selectinload(QueueItem.added_by))


# Highest score first; ties go to whichever song was added first.
UP_NEXT_ORDER = (QueueItem.score.desc(), QueueItem.added_at, QueueItem.id)


async def get_now_playing(session: AsyncSession, room_id: int) -> QueueItem | None:
    return await session.scalar(
        select(QueueItem)
        .where(QueueItem.room_id == room_id, QueueItem.status == "playing")
        .options(*WITH_DETAILS)
    )


async def get_history(
    session: AsyncSession, room_id: int, limit: int = DEFAULT_LIMIT, offset: int = 0
) -> list[QueueItem]:
    """One page of the songs that have played, most recent first."""
    result = await session.scalars(
        select(QueueItem)
        .where(QueueItem.room_id == room_id, QueueItem.status == "played")
        .order_by(QueueItem.played_at.desc(), QueueItem.id.desc())
        .offset(offset)
        .limit(limit)
        .options(*WITH_DETAILS)
    )
    return list(result)


async def advance(session: AsyncSession, room: Room) -> QueueItem | None:
    """Finish the current song and start the highest-ranked queued one.

    Returns the song that's now playing, or None if the queue was empty. RoomGoneError if
    the room is closed or expired.
    """
    # Lock this room's row until we commit. If the host double-clicks "next", the second
    # request waits here instead of both requests picking the same song. populate_existing
    # re-reads the row under the lock, so a room closed a moment ago is seen as closed.
    locked = await session.scalar(
        select(Room)
        .where(Room.id == room.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    ensure_open(locked)

    current = await session.scalar(
        select(QueueItem).where(QueueItem.room_id == room.id, QueueItem.status == "playing")
    )
    if current is not None:
        current.status = "played"

    # Highest score first; ties go to whichever song was added first.
    upcoming = await session.scalar(
        select(QueueItem)
        .where(QueueItem.room_id == room.id, QueueItem.status == "queued")
        .order_by(*UP_NEXT_ORDER)
        .limit(1)
    )
    if upcoming is not None:
        upcoming.status = "playing"
        upcoming.played_at = datetime.now(UTC)

    await session.commit()
    if upcoming is None:
        return None
    return await get_now_playing(session, room.id)  # reload with track and added_by
