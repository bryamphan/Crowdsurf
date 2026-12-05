"""Guest endpoints: join a room, list who's in it, and kick someone."""

from fastapi import APIRouter, Depends, HTTPException, status
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import get_session
from app.core.pagination import Page, page_params
from app.core.redis import get_redis
from app.core.security import get_current_guest, get_owned_room, get_room
from app.models import Guest, Room
from app.schemas.guests import GuestJoin, GuestJoinOut, GuestOut, GuestUpdate
from app.services import guests as guest_service
from app.services import rooms as room_service
from app.services.guests import NicknameTakenError
from app.services.pubsub import publish
from app.services.rooms import RoomGoneError, RoomLockedError

router = APIRouter(prefix="/rooms", tags=["guests"])


@router.post("/{code}/join", status_code=status.HTTP_201_CREATED, response_model=GuestJoinOut)
async def join_room(
    code: str,
    body: GuestJoin,
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Join a room with a nickname and receive a guest token.

    404 if no room has that code, 410 if it's closed or expired, 403 if the host locked it,
    409 if the nickname is taken in this room.
    """
    room = await room_service.get_room_by_code(session, code)
    if room is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "No room with that code")
    try:
        guest, token = await guest_service.join_room(session, room, body.nickname)
    except RoomGoneError as e:
        raise HTTPException(status.HTTP_410_GONE, str(e)) from None
    except RoomLockedError as e:
        raise HTTPException(status.HTTP_403_FORBIDDEN, str(e)) from None
    except NicknameTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That nickname is taken in this room"
        ) from None
    await publish(redis, room.id, "guests_updated")
    return GuestJoinOut(token=token, guest=guest, room=room)


@router.get("/{room_id}/guests", response_model=list[GuestOut])
async def list_guests(
    room: Room = Depends(get_room),
    page: Page = Depends(page_params),
    session: AsyncSession = Depends(get_session),
):
    """Guests in a room, in the order they joined, paged with `?limit=&offset=`.

    Kicked guests are left out.
    """
    return await guest_service.list_guests(session, room.id, page.limit, page.offset)


@router.patch("/{room_id}/guests/{guest_id}", response_model=GuestOut)
async def rename_guest(
    guest_id: int,
    body: GuestUpdate,
    guest: Guest = Depends(get_current_guest),
    room: Room = Depends(get_room),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Change your own nickname. 403 if it's another guest, 409 if the nickname is taken."""
    if guest.id != guest_id or guest.room_id != room.id:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "You can only change your own nickname")
    try:
        guest = await guest_service.rename_guest(session, room, guest, body.nickname)
    except RoomGoneError as e:
        raise HTTPException(status.HTTP_410_GONE, str(e)) from None
    except NicknameTakenError:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "That nickname is taken in this room"
        ) from None
    await publish(redis, room.id, "guests_updated")
    return guest


@router.delete("/{room_id}/guests/{guest_id}", status_code=status.HTTP_204_NO_CONTENT)
async def kick_guest(
    guest_id: int,
    room: Room = Depends(get_owned_room),
    session: AsyncSession = Depends(get_session),
    redis: Redis = Depends(get_redis),
):
    """Kick a guest. Host only. 404 if the guest isn't in this room; kicking twice is fine."""
    guest = await guest_service.get_guest_in_room(session, room.id, guest_id)
    if guest is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Guest not found in this room")
    await guest_service.kick_guest(session, guest)
    await publish(redis, room.id, "guests_updated")
