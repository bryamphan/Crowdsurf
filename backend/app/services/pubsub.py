"""Live updates: publish room events to Redis, and listen for them.

Events are small "something changed" messages, and phones re-fetch whatever data they
need. Every API server listens on the room's channel, so an event published by one
server reaches phones connected to any of them.

    {"type": "queue_updated"}   a song was added, removed, or voted on
    {"type": "now_playing"}     the host moved to the next song (the queue changed too)
    {"type": "room_closed"}     the host ended the party
    {"type": "guests_updated"}  someone joined or was kicked
"""

import json
import logging
from collections.abc import AsyncIterator
from typing import Literal

from redis.asyncio import Redis
from redis.exceptions import RedisError

logger = logging.getLogger(__name__)

EventType = Literal["queue_updated", "now_playing", "room_closed", "guests_updated"]


def channel(room_id: int) -> str:
    """The Redis channel for a room's events, e.g. 'room:5'."""
    return f"room:{room_id}"


async def publish(redis: Redis, room_id: int, event_type: EventType) -> None:
    """Tell everyone watching this room that something changed.

    Never raises. The action that caused the event is already saved in Postgres, so if
    Redis is down, phones just miss one live update and catch up on their next refresh.
    """
    try:
        await redis.publish(channel(room_id), json.dumps({"type": event_type}))
    except RedisError:
        logger.warning("Couldn't publish %s for room %s", event_type, room_id, exc_info=True)


async def subscribe(redis: Redis, room_id: int) -> AsyncIterator[dict]:
    """Yield each event published to this room, until the caller stops listening."""
    pubsub = redis.pubsub()
    await pubsub.subscribe(channel(room_id))
    try:
        async for message in pubsub.listen():
            if message["type"] == "message":  # skip Redis's own "subscribed" notices
                yield json.loads(message["data"])
    finally:
        await pubsub.unsubscribe(channel(room_id))
        await pubsub.aclose()
