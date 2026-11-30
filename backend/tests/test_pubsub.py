"""Live updates: publishing and subscribing to room events."""

import asyncio
from contextlib import aclosing

from redis.exceptions import ConnectionError as RedisConnectionError

from app.services.pubsub import channel, publish, subscribe

# Pub/sub channels are shared across Redis DB numbers, so use room ids no other test or
# dev data will be using.
ROOM = 900_001
OTHER_ROOM = 900_002


async def wait_for_listener(redis, room_id: int) -> None:
    """Wait until something is subscribed to the room. Publishing before then is lost."""
    for _ in range(100):
        [(_, count)] = await redis.pubsub_numsub(channel(room_id))
        if count:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("nobody subscribed in time")


async def test_subscriber_receives_published_events(redis):
    async with aclosing(subscribe(redis, ROOM)) as events:
        first = asyncio.ensure_future(anext(events))
        await wait_for_listener(redis, ROOM)
        await publish(redis, ROOM, "queue_updated")
        assert await asyncio.wait_for(first, timeout=2) == {"type": "queue_updated"}


async def test_events_stay_in_their_own_room(redis):
    async with aclosing(subscribe(redis, ROOM)) as events:
        first = asyncio.ensure_future(anext(events))
        await wait_for_listener(redis, ROOM)
        await publish(redis, OTHER_ROOM, "queue_updated")  # should not arrive
        await publish(redis, ROOM, "now_playing")
        assert await asyncio.wait_for(first, timeout=2) == {"type": "now_playing"}


async def test_stopping_unsubscribes(redis):
    async with aclosing(subscribe(redis, ROOM)) as events:
        first = asyncio.ensure_future(anext(events))
        await wait_for_listener(redis, ROOM)
        await publish(redis, ROOM, "queue_updated")
        await first
    [(_, count)] = await redis.pubsub_numsub(channel(ROOM))
    assert count == 0


async def test_publish_never_raises_when_redis_is_down(redis, monkeypatch):
    async def broken(*args, **kwargs):
        raise RedisConnectionError("Redis is down")

    monkeypatch.setattr(redis, "publish", broken)
    await publish(redis, ROOM, "queue_updated")  # logs a warning instead of raising
