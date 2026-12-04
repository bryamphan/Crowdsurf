"""Request and response shapes for guests."""

from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, ConfigDict, StringConstraints

from app.schemas.rooms import RoomOut

# Spaces around the nickname are trimmed; 30 matches guests.nickname (String(30)).
Nickname = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=30)]


class GuestJoin(BaseModel):
    nickname: Nickname


class GuestUpdate(BaseModel):
    nickname: Nickname


class GuestOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)  # lets us return a Guest model directly

    id: int
    nickname: str
    joined_at: datetime


class GuestJoinOut(BaseModel):
    """What a guest gets back when they join.

    token is shown only this once (we store just its hash). Send it as
    `Authorization: Bearer <token>` on guest endpoints. room.id is what every other
    /rooms/{room_id}/... endpoint uses.
    """

    token: str
    guest: GuestOut
    room: RoomOut
