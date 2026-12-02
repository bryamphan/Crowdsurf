"""Queue request bodies, and how a queue item looks in API responses.

Shared by playback (now-playing, history, next), the queue endpoints, and the WebSocket
events, so the frontend renders a song the same way everywhere.
"""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class TrackIn(BaseModel):
    # justin's code (removing the fields due to security issue)
    # accepts body of itunes track id
    # external_id: str = Field(min_length=1, max_length=64)
    # title: str = Field(min_length=1, max_length=255)
    # artist: str = Field(min_length=1, max_length=255)
    # album_art_url: str | None = Field(default=None, max_length=500)
    # preview_url: str | None = Field(default=None, max_length=500)
    # duration_ms: int | None = Field(default=None, ge=0)
    external_id: str = Field(pattern=r"^\d{1,20}$")


class VoteIn(BaseModel):
    value: Literal[1, -1, 0]  # 0 clears your vote


class TrackOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    external_id: str
    title: str
    artist: str
    album_art_url: str | None
    preview_url: str | None
    duration_ms: int | None


class AddedBy(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    nickname: str


class QueueItemOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    status: str
    score: int
    added_at: datetime
    played_at: datetime | None
    track: TrackOut
    added_by: AddedBy
