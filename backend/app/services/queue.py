"""Queue logic: adding, removing, and voting on songs."""

from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import DEFAULT_LIMIT
from app.models import Guest, Host, QueueItem, Room, Track, Vote
from app.schemas.queue import TrackIn
from app.services import itunes
from app.services.playback import UP_NEXT_ORDER, WITH_DETAILS
from app.services.rooms import RoomNotFoundError, get_open_room


class NotAllowedError(Exception):
    """The caller can't do this: not in the room, not its host, or not their song."""


class SongNotFoundError(Exception):
    """iTunes has no playable song with that id, or this room has no such queue item."""


class SongConflictError(Exception):
    """The song is already queued or playing, or it has already left the queue."""


async def get_queue(
    session: AsyncSession, room_id: int, limit: int = DEFAULT_LIMIT, offset: int = 0
) -> list[QueueItem]:
    """One page of the ranked queue, highest score first. RoomNotFoundError if no room."""
    if await session.get(Room, room_id) is None:
        raise RoomNotFoundError("Room not found")
    result = await session.scalars(
        select(QueueItem)
        .where(QueueItem.room_id == room_id, QueueItem.status == "queued")
        .order_by(*UP_NEXT_ORDER)
        .offset(offset)
        .limit(limit)
        .options(*WITH_DETAILS)
    )
    return list(result)


async def add_song(session: AsyncSession, room_id: int, guest: Guest, song: TrackIn) -> QueueItem:
    await _guest_room(session, room_id, guest)

    # don't allow the same song twice if it's already queued or playing
    duplicate = await session.scalar(
        select(QueueItem.id)
        .join(Track, QueueItem.track_id == Track.id)
        .where(
            QueueItem.room_id == room_id,
            Track.external_id == song.external_id,
            QueueItem.status.in_(("queued", "playing")),
        )
    )
    if duplicate is not None:
        raise SongConflictError("That song is already in the queue")

    # reuse the track row if someone added this song before
    track_id = await session.scalar(select(Track.id).where(Track.external_id == song.external_id))
    if track_id is None:
        # first time anyone adds this song: get the real details from iTunes, never
        # from the request, since every room shares the tracks table.
        found = await itunes.lookup(song.external_id)  # ITunesUnavailableError -> 502 in router
        if found is None:
            raise SongNotFoundError("Song not found")
        track_id = await session.scalar(
            insert(Track)
            .values(**found.model_dump())
            .on_conflict_do_update(
                index_elements=[Track.external_id],
                set_=found.model_dump(exclude={"external_id"}),
            )
            .returning(Track.id)
        )

    item = QueueItem(room_id=room_id, track_id=track_id, added_by_guest_id=guest.id)
    session.add(item)
    await session.commit()
    return await _get_item(session, room_id, item.id)


async def remove_song(
    session: AsyncSession, room_id: int, item_id: int, caller: Host | Guest
) -> None:
    if isinstance(caller, Host):
        room = await get_open_room(session, room_id)
        if room.host_id != caller.id:
            raise NotAllowedError("Only the room's host can do this")
    else:
        await _guest_room(session, room_id, caller)
    item = await _queued_item(session, room_id, item_id)
    if isinstance(caller, Guest) and item.added_by_guest_id != caller.id:
        raise NotAllowedError("You can only remove songs you added")
    item.status = "removed"
    await session.commit()


async def vote(
    session: AsyncSession, room_id: int, item_id: int, guest: Guest, value: int
) -> QueueItem:
    await _guest_room(session, room_id, guest)
    item = await _queued_item(session, room_id, item_id)

    if value == 0:
        await session.execute(
            delete(Vote).where(Vote.guest_id == guest.id, Vote.queue_item_id == item.id)
        )
    else:
        # one vote per guest per song, so voting again just updates it
        await session.execute(
            insert(Vote)
            .values(guest_id=guest.id, queue_item_id=item.id, value=value)
            .on_conflict_do_update(
                index_elements=[Vote.guest_id, Vote.queue_item_id],
                set_={"value": value, "voted_at": func.now()},
            )
        )
    await session.commit()
    return await _get_item(session, room_id, item.id)


async def _guest_room(session: AsyncSession, room_id: int, guest: Guest) -> Room:
    room = await get_open_room(session, room_id)
    if guest.room_id != room.id:
        raise NotAllowedError("You're not in this room")
    return room


async def _queued_item(session: AsyncSession, room_id: int, item_id: int) -> QueueItem:
    item = await _get_item(session, room_id, item_id)
    if item is None:
        raise SongNotFoundError("Song not found in this room")
    if item.status != "queued":
        raise SongConflictError("This song isn't in the queue anymore")
    return item


async def _get_item(session: AsyncSession, room_id: int, item_id: int) -> QueueItem | None:
    # populate_existing so the score is re-read after a vote
    return await session.scalar(
        select(QueueItem)
        .where(QueueItem.id == item_id, QueueItem.room_id == room_id)
        .options(*WITH_DETAILS)
        .execution_options(populate_existing=True)
    )
