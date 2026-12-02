"""Rooms: create, update, close, and check whether a room is still open."""

from datetime import UTC, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.models import Host, Room
from app.schemas.rooms import RoomUpdate
from app.services.join_codes import generate_join_code

# A collision is very unlikely (about 887 million codes), so a few tries is plenty.
MAX_CODE_ATTEMPTS = 5

# Names of the database rules a new room can break (see models/room.py).
JOIN_CODE_TAKEN = "rooms_join_code_key"
HOST_HAS_OPEN_ROOM = "uq_rooms_one_open_per_host"


class JoinCodeUnavailableError(Exception):
    """Couldn't find an unused join code after MAX_CODE_ATTEMPTS tries."""


class HostHasOpenRoomError(Exception):
    """The host already has an open room; they must close it first."""


class RoomNotFoundError(Exception):
    """No room has that id."""


class RoomGoneError(Exception):
    """The room was closed or has expired. The message says which."""


class RoomLockedError(Exception):
    """The host locked the room, so no new guests can join."""


def _broken_rule(error: IntegrityError) -> str | None:
    """The name of the database rule an insert broke, e.g. 'rooms_join_code_key'."""
    return getattr(error.orig.__cause__, "constraint_name", None)


async def create_room(session: AsyncSession, host: Host, mode: str) -> Room:
    """Create an open room for this host with a fresh, unused join code."""
    now = datetime.now(UTC)
    lifetime = timedelta(hours=get_settings().room_ttl_hours)

    # The one-open-room rule only looks at closed_at, so a room that expired but was
    # never closed would block the host forever. Close those first, as of when they expired.
    await session.execute(
        update(Room)
        .where(Room.host_id == host.id, Room.closed_at.is_(None), Room.expires_at <= now)
        .values(closed_at=Room.expires_at)
    )

    for _ in range(MAX_CODE_ATTEMPTS):
        room = Room(
            host_id=host.id,
            join_code=generate_join_code(),
            mode=mode,
            is_locked=False,
            expires_at=now + lifetime,
        )
        try:
            async with session.begin_nested():  # savepoint: a failure undoes only this insert
                session.add(room)
        except IntegrityError as e:
            rule = _broken_rule(e)
            if rule == HOST_HAS_OPEN_ROOM:
                raise HostHasOpenRoomError from e
            if rule == JOIN_CODE_TAKEN:
                continue  # try another code
            raise  # a rule we didn't expect: don't hide it
        await session.commit()
        await session.refresh(room)  # load created_at, which the database fills in
        return room

    raise JoinCodeUnavailableError


async def update_room(session: AsyncSession, room: Room, changes: RoomUpdate) -> Room:
    """Apply only the fields the client sent (is_locked and/or mode)."""
    ensure_open(room)
    for field, value in changes.model_dump(exclude_none=True).items():
        setattr(room, field, value)
    await session.commit()
    await session.refresh(room)
    return room


async def close_room(session: AsyncSession, room: Room) -> Room:
    """Mark the room closed. The row is kept so guests, queue, and history survive."""
    if room.closed_at is None:  # closing twice keeps the original time
        room.closed_at = datetime.now(UTC)
        await session.commit()
        await session.refresh(room)
    return room


def ensure_open(room: Room) -> Room:
    """Return the room if it's still usable. RoomGoneError if it was closed or has expired."""
    if room.closed_at is not None:
        raise RoomGoneError("This room is closed")
    if room.expires_at <= datetime.now(UTC):
        raise RoomGoneError("This room has expired")
    return room


async def get_open_room(session: AsyncSession, room_id: int) -> Room:
    """The room with this id, if it's still open. RoomNotFoundError or RoomGoneError if not."""
    room = await session.get(Room, room_id)
    if room is None:
        raise RoomNotFoundError("Room not found")
    return ensure_open(room)


async def get_room_by_code(session: AsyncSession, code: str) -> Room | None:
    """The room with this join code, open or not. Codes are stored uppercase."""
    return await session.scalar(select(Room).where(Room.join_code == code.upper()))


async def get_current_room(session: AsyncSession, host: Host) -> Room | None:
    """The host's open room, if they have one (so they can get back to it)."""
    return await session.scalar(
        select(Room).where(
            Room.host_id == host.id,
            Room.closed_at.is_(None),
            Room.expires_at > datetime.now(UTC),
        )
    )
