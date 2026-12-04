"""The seed script (backend/seed.py): sample data that works through the real API."""

import pytest
from sqlalchemy import func, select

from app.core.security import decode_host_token, hash_guest_token, verify_password
from app.models import Guest, Host, QueueItem, Room, Track
from seed import (
    GUEST_NICKNAMES,
    HOST_EMAIL,
    HOST_PASSWORD,
    JOIN_CODE,
    PLAYED,
    QUEUED,
    SAMPLE_TRACKS,
    AlreadySeededError,
    reset,
    seed,
)

API = "/api/v1"


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


async def test_seed_builds_the_demo_party(session):
    result = await seed(session)

    assert result.host.email == HOST_EMAIL
    assert verify_password(HOST_PASSWORD, result.host.password_hash)
    assert decode_host_token(result.host_token) == result.host.id

    assert result.room.join_code == JOIN_CODE
    assert result.room.host_id == result.host.id and result.room.closed_at is None

    assert [g.nickname for g, _ in result.guests] == GUEST_NICKNAMES
    for guest, token in result.guests:
        assert guest.token_hash == hash_guest_token(token)  # the raw token is never stored

    by_status = dict(
        (
            await session.execute(
                select(QueueItem.status, func.count())
                .where(QueueItem.room_id == result.room.id)
                .group_by(QueueItem.status)
            )
        ).all()
    )
    assert by_status == {"queued": len(QUEUED), "playing": 1, "played": len(PLAYED)}
    assert (result.queued, result.playing, result.played) == (len(QUEUED), 1, len(PLAYED))


async def test_seeded_queue_is_ranked_through_the_api(client, session):
    result = await seed(session)

    resp = await client.get(f"{API}/rooms/{JOIN_CODE}")
    assert resp.status_code == 200
    room_id = resp.json()["id"]
    assert room_id == result.room.id

    queue = (await client.get(f"{API}/rooms/{room_id}/queue")).json()
    scores = [item["score"] for item in queue]
    assert scores == sorted(scores, reverse=True)
    assert scores == [3, 2, 0, 0, -3]  # the votes in seed.QUEUED, ranked
    assert queue[0]["track"]["title"] == SAMPLE_TRACKS[3]["title"]

    now_playing = (await client.get(f"{API}/rooms/{room_id}/now-playing")).json()
    assert now_playing["track"]["title"] == SAMPLE_TRACKS[2]["title"]

    history = (await client.get(f"{API}/rooms/{room_id}/history")).json()
    assert [h["track"]["title"] for h in history] == [
        SAMPLE_TRACKS[1]["title"],  # most recent first
        SAMPLE_TRACKS[0]["title"],
    ]


async def test_seeded_tokens_work_through_the_api(client, session):
    result = await seed(session)
    room_id = result.room.id

    me = await client.get(f"{API}/auth/me", headers=bearer(result.host_token))
    assert me.status_code == 200 and me.json()["email"] == HOST_EMAIL

    login = await client.post(
        f"{API}/auth/login", json={"email": HOST_EMAIL, "password": HOST_PASSWORD}
    )
    assert login.status_code == 200

    _, guest_token = result.guests[0]
    top = (await client.get(f"{API}/rooms/{room_id}/queue")).json()[0]
    resp = await client.put(
        f"{API}/rooms/{room_id}/queue/{top['id']}/vote",
        json={"value": -1},
        headers=bearer(guest_token),
    )
    assert resp.status_code == 200
    assert resp.json()["score"] == top["score"] - 2  # their +1 became a -1

    skipped = await client.post(f"{API}/rooms/{room_id}/next", headers=bearer(result.host_token))
    assert skipped.status_code == 200
    assert skipped.json()["track"]["title"] == SAMPLE_TRACKS[4]["title"]  # new top after the vote


async def test_seeding_twice_is_refused(session):
    await seed(session)
    with pytest.raises(AlreadySeededError):
        await seed(session)


async def test_reset_removes_the_demo_party(session):
    result = await seed(session)
    room_id = result.room.id

    assert await reset(session) is True

    assert await session.scalar(select(Host).where(Host.email == HOST_EMAIL)) is None
    assert await session.get(Room, room_id) is None
    assert await session.scalar(select(func.count()).where(Guest.room_id == room_id)) == 0
    sample_ids = [t["external_id"] for t in SAMPLE_TRACKS]
    assert await session.scalar(select(func.count()).where(Track.external_id.in_(sample_ids))) == 0

    assert await reset(session) is False  # nothing left to remove
    await seed(session)  # and it can be built again


async def test_reset_keeps_a_sample_track_another_room_uses(
    session, make_room, make_guest, make_queue_item
):
    await seed(session)
    track = await session.scalar(
        select(Track).where(Track.external_id == SAMPLE_TRACKS[0]["external_id"])
    )
    track_id = track.id  # read it now: reset() expires every object in the session
    other_room = await make_room()
    guest = await make_guest(room=other_room)
    await make_queue_item(room=other_room, track=track, added_by=guest)

    await reset(session)

    assert await session.get(Track, track_id) is not None
