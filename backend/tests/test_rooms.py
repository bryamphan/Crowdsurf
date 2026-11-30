"""Rooms: create, look up, update, and close."""

from datetime import UTC, datetime, timedelta

from app.services.join_codes import ALPHABET, CODE_LENGTH

ROOMS = "/api/v1/rooms"


async def test_create_room(client, make_host, auth_headers):
    host = await make_host()
    resp = await client.post(ROOMS, json={}, headers=auth_headers(host))
    assert resp.status_code == 201
    body = resp.json()
    assert body["mode"] == "vote" and body["is_locked"] is False and body["closed_at"] is None
    assert len(body["join_code"]) == CODE_LENGTH
    assert all(c in ALPHABET for c in body["join_code"])
    assert "host_id" not in body


async def test_create_requires_login(client):
    assert (await client.post(ROOMS, json={})).status_code == 401


async def test_create_rejects_unknown_mode(client, make_host, auth_headers):
    host = await make_host()
    resp = await client.post(ROOMS, json={"mode": "fifo"}, headers=auth_headers(host))
    assert resp.status_code == 422


async def test_second_open_room_is_409(client, make_host, auth_headers):
    host = await make_host()
    assert (await client.post(ROOMS, json={}, headers=auth_headers(host))).status_code == 201
    assert (await client.post(ROOMS, json={}, headers=auth_headers(host))).status_code == 409


async def test_can_create_after_closing(client, make_host, make_room, auth_headers):
    host = await make_host()
    await make_room(host=host, closed_at=datetime.now(UTC))
    assert (await client.post(ROOMS, json={}, headers=auth_headers(host))).status_code == 201


async def test_expired_room_is_closed_and_does_not_block(
    client, session, make_host, make_room, auth_headers
):
    host = await make_host()
    expired_at = datetime.now(UTC) - timedelta(hours=1)
    old = await make_room(host=host, expires_at=expired_at)
    assert (await client.post(ROOMS, json={}, headers=auth_headers(host))).status_code == 201
    await session.refresh(old)
    assert old.closed_at == expired_at


async def test_join_code_collision_retries(client, make_host, make_room, auth_headers, monkeypatch):
    await make_room(join_code="AAAAAA")
    codes = iter(["AAAAAA", "BBBBBB"])
    monkeypatch.setattr("app.services.rooms.generate_join_code", lambda: next(codes))
    host = await make_host()
    resp = await client.post(ROOMS, json={}, headers=auth_headers(host))
    assert resp.status_code == 201
    assert resp.json()["join_code"] == "BBBBBB"


async def test_current_room(client, make_host, auth_headers):
    host = await make_host()
    assert (await client.get(f"{ROOMS}/current", headers=auth_headers(host))).status_code == 404
    created = (await client.post(ROOMS, json={}, headers=auth_headers(host))).json()
    resp = await client.get(f"{ROOMS}/current", headers=auth_headers(host))
    assert resp.status_code == 200 and resp.json()["id"] == created["id"]


async def test_lookup_by_code(client, make_room):
    room = await make_room(join_code="K7XP2M")
    resp = await client.get(f"{ROOMS}/k7xp2m")
    assert resp.status_code == 200 and resp.json()["id"] == room.id
    assert (await client.get(f"{ROOMS}/ZZZZZZ")).status_code == 404


async def test_lookup_closed_or_expired_is_410(client, make_room):
    await make_room(join_code="CLOSED", closed_at=datetime.now(UTC))
    await make_room(join_code="EXPIRD", expires_at=datetime.now(UTC) - timedelta(minutes=1))
    assert (await client.get(f"{ROOMS}/CLOSED")).status_code == 410
    assert (await client.get(f"{ROOMS}/EXPIRD")).status_code == 410


async def test_update_room(client, make_host, make_room, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    url = f"{ROOMS}/{room.id}"
    resp = await client.patch(url, json={"is_locked": True}, headers=auth_headers(host))
    assert resp.status_code == 200 and resp.json()["is_locked"] is True
    resp = await client.patch(url, json={"mode": None}, headers=auth_headers(host))
    assert resp.status_code == 200 and resp.json()["mode"] == "vote"


async def test_update_rules(client, make_host, make_room, auth_headers):
    host = await make_host()
    stranger = await make_host()
    room = await make_room(host=host)
    closed = await make_room(host=host, closed_at=datetime.now(UTC))
    body = {"is_locked": True}
    patch = client.patch
    assert (await patch(f"{ROOMS}/{room.id}", json=body)).status_code == 401
    resp = await patch(f"{ROOMS}/{room.id}", json=body, headers=auth_headers(stranger))
    assert resp.status_code == 403
    resp = await patch(f"{ROOMS}/{closed.id}", json=body, headers=auth_headers(host))
    assert resp.status_code == 410


async def test_close_room_twice_keeps_first_time(client, make_host, make_room, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    url = f"{ROOMS}/{room.id}"
    assert (await client.delete(url, headers=auth_headers(host))).status_code == 204
    first = room.closed_at
    assert first is not None
    assert (await client.delete(url, headers=auth_headers(host))).status_code == 204
    assert room.closed_at == first
    assert (await client.get(f"{ROOMS}/{room.join_code}")).status_code == 410
