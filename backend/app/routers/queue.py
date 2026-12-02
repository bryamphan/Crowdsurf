"""Queue and voting endpoints: the core of Crowdsurf."""

from fastapi import APIRouter, Depends, HTTPException, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.redis import get_redis
from app.core.security import get_current_guest, get_current_host_or_guest
from app.models import Guest, Host
from app.schemas.queue import QueueItemOut, TrackIn, VoteIn
from app.services import queue as queue_service
from app.services.itunes import ITunesUnavailableError
from app.services.pubsub import publish

router = APIRouter(prefix="/rooms/{room_id}/queue", tags=["queue"])


@router.get("", response_model=list[QueueItemOut])
async def get_queue(room_id: int, session: AsyncSession = Depends(get_session)):
    """Ranked queue, highest score first."""
    return await queue_service.get_queue(session, room_id)


@router.post("", status_code=status.HTTP_201_CREATED, response_model=QueueItemOut)
async def add_to_queue(
    room_id: int,
    song: TrackIn,
    guest: Guest = Depends(get_current_guest),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Add a song by its iTunes id. The server looks up the song's details itself.

    404 if iTunes has no playable song with that id, 409 if it's already queued or
    playing, 502 if iTunes is down. A locked room still accepts songs from its guests.
    """
    try:
        item = await queue_service.add_song(session, room_id, guest, song)
    except ITunesUnavailableError:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Song lookup is unavailable, please try again"
        ) from None
    await publish(redis, room_id, "queue_updated")
    return item


@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_from_queue(
    room_id: int,
    item_id: int,
    caller: Host | Guest = Depends(get_current_host_or_guest),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Remove a song from the queue: the room's host, or the guest who added it."""
    await queue_service.remove_song(session, room_id, item_id, caller)
    await publish(redis, room_id, "queue_updated")


@router.put("/{item_id}/vote", response_model=QueueItemOut)
async def vote(
    room_id: int,
    item_id: int,
    body: VoteIn,
    guest: Guest = Depends(get_current_guest),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Cast or change a vote: 1, -1, or 0 to clear. Idempotent."""
    item = await queue_service.vote(session, room_id, item_id, guest, body.value)
    await publish(redis, room_id, "queue_updated")
    return item
