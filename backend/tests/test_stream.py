"""The live WebSocket stream: who can connect, and that events reach connected phones."""

import asyncio
import json
from datetime import UTC, datetime, timedelta

from app.main import app
from app.services.pubsub import channel

TIMEOUT = 2  # seconds; nothing here should take anywhere near this long


class FakePhone:
    """A minimal WebSocket client that talks to the app in memory, like `client` does
    for normal requests. (httpx, which `client` uses, can't open WebSockets.)"""

    def __init__(self, room_id: int):
        self._to_app: asyncio.Queue = asyncio.Queue()
        self._from_app: asyncio.Queue = asyncio.Queue()
        path = f"/api/v1/rooms/{room_id}/stream"
        scope = {
            "type": "websocket",
            "asgi": {"version": "3.0"},
            "scheme": "ws",
            "path": path,
            "raw_path": path.encode(),
            "root_path": "",
            "query_string": b"",
            "headers": [],
            "client": ("test", 1234),
            "server": ("test", 80),
            "subprotocols": [],
        }
        self._app = asyncio.ensure_future(app(scope, self._to_app.get, self._from_app.put))

    async def _next_message(self) -> dict:
        return await asyncio.wait_for(self._from_app.get(), TIMEOUT)

    async def connect(self) -> dict:
        """Ask to connect. Returns the server's reply: websocket.accept or websocket.close."""
        await self._to_app.put({"type": "websocket.connect"})
        return await self._next_message()

    async def receive_event(self) -> dict:
        message = await self._next_message()
        assert message["type"] == "websocket.send"
        return json.loads(message["text"])

    async def hang_up(self) -> None:
        await self._to_app.put({"type": "websocket.disconnect", "code": 1000})
        await asyncio.wait_for(self._app, TIMEOUT)


async def wait_for_listener(redis, room_id: int) -> None:
    """Wait until the stream has subscribed in Redis. Events published before then are lost."""
    for _ in range(100):
        [(_, count)] = await redis.pubsub_numsub(channel(room_id))
        if count:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the stream never subscribed")


# --- Who can connect --------------------------------------------------------------


async def test_unknown_room_is_refused(client):
    phone = FakePhone(999_999)
    reply = await phone.connect()
    assert reply["type"] == "websocket.close" and reply["code"] == 4404


async def test_closed_room_is_refused(client, make_room):
    room = await make_room(closed_at=datetime.now(UTC))
    reply = await FakePhone(room.id).connect()
    assert reply["type"] == "websocket.close" and reply["code"] == 4410


async def test_expired_room_is_refused(client, make_room):
    room = await make_room(expires_at=datetime.now(UTC) - timedelta(minutes=1))
    reply = await FakePhone(room.id).connect()
    assert reply["type"] == "websocket.close" and reply["code"] == 4410


async def test_open_room_accepts_anyone(client, redis, make_room):
    room = await make_room()
    phone = FakePhone(room.id)
    assert (await phone.connect())["type"] == "websocket.accept"
    await phone.hang_up()


# --- Events reach the phone ---------------------------------------------------------


async def test_next_song_is_pushed(client, redis, make_host, make_room, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    phone = FakePhone(room.id)
    await phone.connect()
    await wait_for_listener(redis, room.id)

    await client.post(f"/api/v1/rooms/{room.id}/next", headers=auth_headers(host))
    assert await phone.receive_event() == {"type": "now_playing"}
    await phone.hang_up()


async def test_closing_the_room_is_pushed(client, redis, make_host, make_room, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    phone = FakePhone(room.id)
    await phone.connect()
    await wait_for_listener(redis, room.id)

    await client.delete(f"/api/v1/rooms/{room.id}", headers=auth_headers(host))
    assert await phone.receive_event() == {"type": "room_closed"}
    await phone.hang_up()


async def test_join_is_pushed(client, redis, make_room):
    room = await make_room(join_code="LIVE01")
    phone = FakePhone(room.id)
    await phone.connect()
    await wait_for_listener(redis, room.id)

    await client.post(f"/api/v1/rooms/{room.join_code}/join", json={"nickname": "dj"})
    assert await phone.receive_event() == {"type": "guests_updated"}
    await phone.hang_up()


async def test_kick_is_pushed(client, redis, make_host, make_room, make_guest, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    guest = await make_guest(room=room)
    phone = FakePhone(room.id)
    await phone.connect()
    await wait_for_listener(redis, room.id)

    await client.delete(f"/api/v1/rooms/{room.id}/guests/{guest.id}", headers=auth_headers(host))
    assert await phone.receive_event() == {"type": "guests_updated"}
    await phone.hang_up()


async def test_phone_is_told_to_reconnect_if_redis_drops(client, make_room, monkeypatch):
    async def redis_goes_away(redis, room_id):
        raise ConnectionError("Redis restarted")
        yield  # makes this an async generator, like the real subscribe()

    monkeypatch.setattr("app.routers.playback.subscribe", redis_goes_away)
    room = await make_room()
    phone = FakePhone(room.id)
    assert (await phone.connect())["type"] == "websocket.accept"
    reply = await phone._next_message()
    assert reply["type"] == "websocket.close" and reply["code"] == 1011


async def test_hanging_up_stops_listening(client, redis, make_room):
    room = await make_room()
    phone = FakePhone(room.id)
    await phone.connect()
    await wait_for_listener(redis, room.id)
    await phone.hang_up()

    for _ in range(100):  # cleanup runs just after the socket closes
        [(_, count)] = await redis.pubsub_numsub(channel(room.id))
        if count == 0:
            break
        await asyncio.sleep(0.01)
    assert count == 0
