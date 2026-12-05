"""Playback endpoints and the live WebSocket stream."""

import asyncio
import logging
from contextlib import aclosing, suppress

from fastapi import (
    APIRouter,
    Depends,
    HTTPException,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.pagination import Page, page_params
from app.core.redis import get_redis
from app.core.security import get_owned_room, get_room
from app.models import Room
from app.schemas.queue import QueueItemOut
from app.services import rooms as room_service
from app.services.playback import advance, get_history, get_now_playing
from app.services.pubsub import publish, subscribe
from app.services.rooms import RoomGoneError, RoomNotFoundError

logger = logging.getLogger(__name__)

# WebSocket close codes for a refused stream. 4000-4999 are free for apps to define;
# these mirror the HTTP status codes the rest of the API uses.
ROOM_NOT_FOUND = 4404
ROOM_GONE = 4410
LIVE_UPDATES_UNAVAILABLE = 1011  # standard code for "server error"; phones should reconnect

router = APIRouter(prefix="/rooms/{room_id}", tags=["playback"])


@router.post("/next", response_model=QueueItemOut | None)
async def next_track(
    room: Room = Depends(get_owned_room),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Finish the current song and start the highest-ranked one. Host only.

    Returns the song that's now playing, or null if the queue is empty. 410 if the room
    is closed or expired.
    """
    try:
        now_playing = await advance(session, room)
    except RoomGoneError as e:
        raise HTTPException(status.HTTP_410_GONE, str(e)) from None
    await publish(redis, room.id, "now_playing")
    return now_playing


@router.get("/now-playing", response_model=QueueItemOut | None)
async def now_playing(room: Room = Depends(get_room), session: AsyncSession = Depends(get_session)):
    """The song that's playing right now, or null if nothing is."""
    return await get_now_playing(session, room.id)


@router.get("/history", response_model=list[QueueItemOut])
async def history(
    room: Room = Depends(get_room),
    page: Page = Depends(page_params),
    session: AsyncSession = Depends(get_session),
):
    """Songs that have already played, most recent first, paged with `?limit=&offset=`."""
    return await get_history(session, room.id, page.limit, page.offset)


@router.websocket("/stream")
async def stream(
    websocket: WebSocket,
    room_id: int,
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Live updates for a room. Sends {"type": ...} events; see services/pubsub.py.

    Anyone with the room id can listen. The connection is refused with code 4404 if the
    room doesn't exist, or 4410 if it's closed or expired.
    """
    try:
        await room_service.get_open_room(session, room_id)
    except RoomNotFoundError as e:
        await websocket.close(code=ROOM_NOT_FOUND, reason=str(e))
        return
    except RoomGoneError as e:
        await websocket.close(code=ROOM_GONE, reason=str(e))
        return
    # Give the database connection back now: this socket may stay open for hours, and
    # holding a connection per phone would quickly use up the pool.
    await session.commit()

    await websocket.accept()
    # Two jobs run side by side until either one ends: forward events to the phone, and
    # notice when the phone leaves.
    forwarding = asyncio.create_task(_forward_events(websocket, redis, room_id))
    hanging_up = asyncio.create_task(_wait_for_hang_up(websocket))
    done, pending = await asyncio.wait(
        {forwarding, hanging_up}, return_when=asyncio.FIRST_COMPLETED
    )
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)  # let cleanup finish

    if forwarding in done:
        # Forwarding only stops on its own if Redis went away. Close the socket so the
        # phone knows to reconnect instead of silently missing every update.
        if forwarding.exception() is not None:
            logger.warning(
                "Live updates stopped for room %s", room_id, exc_info=forwarding.exception()
            )
        with suppress(RuntimeError, WebSocketDisconnect):
            await websocket.close(code=LIVE_UPDATES_UNAVAILABLE, reason="Live updates unavailable")


async def _forward_events(websocket: WebSocket, redis: Redis, room_id: int) -> None:
    """Send every event published to this room down the WebSocket."""
    async with aclosing(subscribe(redis, room_id)) as events:
        async for event in events:
            await websocket.send_json(event)


async def _wait_for_hang_up(websocket: WebSocket) -> None:
    """Return when the phone disconnects. Phones don't send anything, so we ignore it."""
    with suppress(WebSocketDisconnect):
        while True:
            await websocket.receive_text()
