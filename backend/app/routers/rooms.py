"""Room endpoints: create, look up, update, and close a party room."""

from fastapi import APIRouter, Depends, HTTPException, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.redis import get_redis
from app.core.security import get_current_host, get_owned_room
from app.models import Host, Room
from app.schemas.rooms import RoomCreate, RoomOut, RoomUpdate
from app.services import rooms as room_service
from app.services.pubsub import publish
from app.services.rooms import HostHasOpenRoomError, JoinCodeUnavailableError, RoomGoneError

router = APIRouter(prefix="/rooms", tags=["rooms"])


@router.post("", status_code=status.HTTP_201_CREATED, response_model=RoomOut)
async def create_room(
    body: RoomCreate,
    host: Host = Depends(get_current_host),
    session: AsyncSession = Depends(get_session),
):
    """Create a room. Host only. 409 if the host already has an open room."""
    try:
        return await room_service.create_room(session, host, body.mode)
    except HostHasOpenRoomError:
        raise HTTPException(status.HTTP_409_CONFLICT, "You already have an open room") from None
    except JoinCodeUnavailableError:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE, "Couldn't create a room, please try again"
        ) from None


# Must come before /{code}, or FastAPI would treat "current" as a join code.
@router.get("/current", response_model=RoomOut)
async def current_room(
    host: Host = Depends(get_current_host), session: AsyncSession = Depends(get_session)
):
    """The logged-in host's open room, so they can get back to it. 404 if they have none."""
    room = await room_service.get_current_room(session, host)
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "You don't have an open room")
    return room


@router.get("/{code}", response_model=RoomOut)
async def get_room_by_code(code: str, session: AsyncSession = Depends(get_session)):
    """Look up a room by its join code. 404 if no room has it, 410 if it's closed or expired."""
    room = await room_service.get_room_by_code(session, code)
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No room with that code")
    try:
        return room_service.ensure_open(room)
    except RoomGoneError as e:
        raise HTTPException(status.HTTP_410_GONE, str(e)) from None


@router.patch("/{room_id}", response_model=RoomOut)
async def update_room(
    changes: RoomUpdate,
    room: Room = Depends(get_owned_room),
    session: AsyncSession = Depends(get_session),
):
    """Change room settings (lock, mode). Host only. 410 if the room is closed or expired."""
    try:
        return await room_service.update_room(session, room, changes)
    except RoomGoneError as e:
        raise HTTPException(status.HTTP_410_GONE, str(e)) from None


@router.delete("/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def close_room(
    room: Room = Depends(get_owned_room),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Close a room. Host only. Closing an already-closed room is fine (still 204).

    Tells every connected phone the party is over.
    """
    await room_service.close_room(session, room)
    await publish(redis, room.id, "room_closed")
