"""Guests: join a room, list who's in it, and kick someone."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException
from fastapi.security import HTTPAuthorizationCredentials
from sqlalchemy import select

from app.core.security import get_current_guest, hash_guest_token
from app.models import Guest

ROOMS = "/api/v1/rooms"


# --- Join -------------------------------------------------------------------------


async def test_join_returns_token_guest_and_room(client, session, make_room):
    room = await make_room(join_code="JOINME")
    resp = await client.post(f"{ROOMS}/JOINME/join", json={"nickname": "dj"})
    assert resp.status_code == 201
    body = resp.json()
    assert body["room"]["id"] == room.id
    assert body["guest"]["nickname"] == "dj"
    assert body["token"]

    # Only the hash is stored, and it matches the token we handed out.
    guest = await session.get(Guest, body["guest"]["id"])
    assert guest.room_id == room.id
    assert guest.token_hash == hash_guest_token(body["token"])
    assert guest.token_hash != body["token"]


async def test_join_code_is_case_insensitive(client, make_room):
    room = await make_room(join_code="K7XP2M")
    resp = await client.post(f"{ROOMS}/k7xp2m/join", json={"nickname": "dj"})
    assert resp.status_code == 201 and resp.json()["room"]["id"] == room.id


async def test_join_token_works_as_guest_login(client, session, make_room):
    """The token from join is what guest endpoints accept (via get_current_guest)."""
    await make_room(join_code="TOKENS")
    token = (await client.post(f"{ROOMS}/TOKENS/join", json={"nickname": "dj"})).json()["token"]
    found = await session.scalar(select(Guest).where(Guest.token_hash == hash_guest_token(token)))
    assert found is not None and found.nickname == "dj"


async def test_join_trims_nickname(client, make_room):
    await make_room(join_code="TRIMME")
    resp = await client.post(f"{ROOMS}/TRIMME/join", json={"nickname": "  dj  "})
    assert resp.status_code == 201 and resp.json()["guest"]["nickname"] == "dj"


async def test_join_rejects_bad_nickname(client, make_room):
    await make_room(join_code="BADNIK")
    for nickname in ["", "   ", "x" * 31]:
        resp = await client.post(f"{ROOMS}/BADNIK/join", json={"nickname": nickname})
        assert resp.status_code == 422, nickname
    assert (await client.post(f"{ROOMS}/BADNIK/join", json={})).status_code == 422


async def test_join_unknown_code_is_404(client):
    assert (await client.post(f"{ROOMS}/ZZZZZZ/join", json={"nickname": "dj"})).status_code == 404


async def test_join_closed_or_expired_is_410(client, make_room):
    await make_room(join_code="CLOSED", closed_at=datetime.now(UTC))
    await make_room(join_code="EXPIRD", expires_at=datetime.now(UTC) - timedelta(minutes=1))
    for code in ["CLOSED", "EXPIRD"]:
        resp = await client.post(f"{ROOMS}/{code}/join", json={"nickname": "dj"})
        assert resp.status_code == 410, code


async def test_join_locked_is_403(client, make_room):
    await make_room(join_code="LOCKED", is_locked=True)
    resp = await client.post(f"{ROOMS}/LOCKED/join", json={"nickname": "dj"})
    assert resp.status_code == 403


async def test_join_taken_nickname_is_409(client, make_room, make_guest):
    room = await make_room(join_code="TAKEN1")
    await make_guest(room=room, nickname="dj")
    resp = await client.post(f"{ROOMS}/TAKEN1/join", json={"nickname": "dj"})
    assert resp.status_code == 409


async def test_kicked_guest_keeps_nickname(client, make_room, make_guest):
    """A kicked guest can't come back under the same name and pretend to be someone new."""
    room = await make_room(join_code="KICKED")
    await make_guest(room=room, nickname="dj", is_kicked=True)
    resp = await client.post(f"{ROOMS}/KICKED/join", json={"nickname": "dj"})
    assert resp.status_code == 409


async def test_same_nickname_in_different_rooms(client, make_room, make_guest):
    other = await make_room()
    await make_guest(room=other, nickname="dj")
    await make_room(join_code="FRESH1")
    assert (await client.post(f"{ROOMS}/FRESH1/join", json={"nickname": "dj"})).status_code == 201


# --- List -------------------------------------------------------------------------


async def test_list_guests(client, make_room, make_guest):
    room = await make_room()
    first = await make_guest(room=room, nickname="first")
    second = await make_guest(room=room, nickname="second")
    await make_guest(room=room, nickname="gone", is_kicked=True)
    await make_guest(nickname="elsewhere")  # another room

    resp = await client.get(f"{ROOMS}/{room.id}/guests")
    assert resp.status_code == 200
    body = resp.json()
    assert [g["id"] for g in body] == [first.id, second.id]
    assert set(body[0]) == {"id", "nickname", "joined_at"}  # no token or token_hash


async def test_list_guests_empty(client, make_room):
    room = await make_room()
    resp = await client.get(f"{ROOMS}/{room.id}/guests")
    assert resp.status_code == 200 and resp.json() == []


async def test_list_guests_unknown_room_is_404(client):
    assert (await client.get(f"{ROOMS}/999999/guests")).status_code == 404


# --- Kick -------------------------------------------------------------------------


async def test_kick_guest(client, session, make_host, make_room, make_guest, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    guest = await make_guest(room=room)

    resp = await client.delete(f"{ROOMS}/{room.id}/guests/{guest.id}", headers=auth_headers(host))
    assert resp.status_code == 204
    await session.refresh(guest)
    assert guest.is_kicked is True
    assert (await client.get(f"{ROOMS}/{room.id}/guests")).json() == []


async def test_kicked_guest_token_is_rejected(
    client, session, make_host, make_room, make_guest, auth_headers
):
    """After a kick, get_current_guest (used by every guest endpoint) answers 403."""
    host = await make_host()
    room = await make_room(host=host)
    guest = await make_guest(room=room)
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=guest.token)
    assert (await get_current_guest(creds, session)).id == guest.id

    await client.delete(f"{ROOMS}/{room.id}/guests/{guest.id}", headers=auth_headers(host))
    with pytest.raises(HTTPException) as err:
        await get_current_guest(creds, session)
    assert err.value.status_code == 403


async def test_kick_twice_is_fine(client, make_host, make_room, make_guest, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    guest = await make_guest(room=room, is_kicked=True)
    resp = await client.delete(f"{ROOMS}/{room.id}/guests/{guest.id}", headers=auth_headers(host))
    assert resp.status_code == 204


async def test_kick_requires_login(client, make_guest):
    guest = await make_guest()
    resp = await client.delete(f"{ROOMS}/{guest.room_id}/guests/{guest.id}")
    assert resp.status_code == 401


async def test_kick_by_other_host_is_403(client, make_host, make_room, make_guest, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    stranger = await make_host()
    resp = await client.delete(
        f"{ROOMS}/{room.id}/guests/{guest.id}", headers=auth_headers(stranger)
    )
    assert resp.status_code == 403


async def test_guest_cannot_kick(client, make_room, make_guest, auth_headers):
    room = await make_room()
    victim = await make_guest(room=room)
    attacker = await make_guest(room=room)
    resp = await client.delete(
        f"{ROOMS}/{room.id}/guests/{victim.id}", headers=auth_headers(attacker)
    )
    assert resp.status_code == 401


async def test_kick_guest_from_another_room_is_404(
    client, make_host, make_room, make_guest, auth_headers
):
    host = await make_host()
    room = await make_room(host=host)
    outsider = await make_guest()  # in a different room
    resp = await client.delete(
        f"{ROOMS}/{room.id}/guests/{outsider.id}", headers=auth_headers(host)
    )
    assert resp.status_code == 404


# --- Rename -----------------------------------------------------------------------


async def rename(client, guest, nickname, headers=None):
    url = f"{ROOMS}/{guest.room_id}/guests/{guest.id}"
    return await client.patch(url, json={"nickname": nickname}, headers=headers)


async def test_guest_renames_themselves(client, make_guest, auth_headers):
    guest = await make_guest(nickname="old")
    resp = await rename(client, guest, "new", auth_headers(guest))
    assert resp.status_code == 200 and resp.json()["nickname"] == "new"
    guests = (await client.get(f"{ROOMS}/{guest.room_id}/guests")).json()
    assert [g["nickname"] for g in guests] == ["new"]


async def test_rename_requires_your_own_token(client, make_room, make_guest, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    other = await make_guest(room=room)
    assert (await rename(client, guest, "new")).status_code == 401
    assert (await rename(client, guest, "new", auth_headers(other))).status_code == 403


async def test_rename_rejects_blank_or_taken_nickname(client, make_room, make_guest, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    await make_guest(room=room, nickname="taken")
    assert (await rename(client, guest, "  ", auth_headers(guest))).status_code == 422
    assert (await rename(client, guest, "taken", auth_headers(guest))).status_code == 409


async def test_rename_in_closed_room_is_410(client, make_room, make_guest, auth_headers):
    guest = await make_guest(room=await make_room(closed_at=datetime.now(UTC)))
    assert (await rename(client, guest, "new", auth_headers(guest))).status_code == 410
