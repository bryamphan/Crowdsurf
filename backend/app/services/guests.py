"""Guests: join a room, list who's in it, and kick someone."""

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import DEFAULT_LIMIT
from app.core.security import new_guest_token
from app.models import Guest, Room
from app.services.rooms import RoomLockedError, ensure_open

# Name Postgres gives the UniqueConstraint("room_id", "nickname") in models/guest.py.
NICKNAME_TAKEN = "guests_room_id_nickname_key"


class NicknameTakenError(Exception):
    """Someone in this room already has that nickname (kicked guests keep theirs)."""


def _broken_rule(error: IntegrityError) -> str | None:
    """The name of the database rule an insert broke, e.g. 'guests_room_id_nickname_key'."""
    return getattr(error.orig.__cause__, "constraint_name", None)


async def join_room(session: AsyncSession, room: Room, nickname: str) -> tuple[Guest, str]:
    """Add a guest to the room. Returns (guest, raw token to hand to them once).

    RoomGoneError if the room is closed or expired, RoomLockedError if the host locked it,
    NicknameTakenError if someone in the room already has that nickname.
    """
    ensure_open(room)
    if room.is_locked:
        raise RoomLockedError("This room is locked")
    token, token_hash = new_guest_token()
    guest = Guest(room_id=room.id, nickname=nickname, token_hash=token_hash, is_kicked=False)
    try:
        async with session.begin_nested():  # savepoint: a failure undoes only this insert
            session.add(guest)
    except IntegrityError as e:
        if _broken_rule(e) == NICKNAME_TAKEN:
            raise NicknameTakenError from e
        raise  # a rule we didn't expect: don't hide it
    await session.commit()
    await session.refresh(guest)  # load joined_at, which the database fills in
    return guest, token


async def list_guests(
    session: AsyncSession, room_id: int, limit: int = DEFAULT_LIMIT, offset: int = 0
) -> list[Guest]:
    """One page of the guests still in the room, in the order they joined.

    Kicked guests are left out.
    """
    result = await session.scalars(
        select(Guest)
        .where(Guest.room_id == room_id, Guest.is_kicked.is_(False))
        .order_by(Guest.joined_at, Guest.id)
        .offset(offset)
        .limit(limit)
    )
    return list(result)


async def get_guest_in_room(session: AsyncSession, room_id: int, guest_id: int) -> Guest | None:
    """The guest with this id, only if they belong to this room."""
    return await session.scalar(select(Guest).where(Guest.id == guest_id, Guest.room_id == room_id))


async def rename_guest(session: AsyncSession, room: Room, guest: Guest, nickname: str) -> Guest:
    """Change a guest's nickname. Same errors as join_room, except a locked room is fine."""
    ensure_open(room)
    try:
        async with session.begin_nested():  # savepoint: a failure undoes only this change
            guest.nickname = nickname
    except IntegrityError as e:
        if _broken_rule(e) == NICKNAME_TAKEN:
            raise NicknameTakenError from e
        raise
    await session.commit()
    return guest


async def kick_guest(session: AsyncSession, guest: Guest) -> Guest:
    """Mark the guest kicked. The row is kept so the songs they added stay in the queue.

    get_current_guest (core/security.py) already answers 403 for a kicked guest's token.
    """
    if not guest.is_kicked:  # kicking twice is fine
        guest.is_kicked = True
        await session.commit()
    return guest
