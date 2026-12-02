"""Tests for the queue and voting endpoints."""

import asyncio
from contextlib import aclosing
from datetime import UTC, datetime, timedelta

import pytest

from app.services.pubsub import subscribe
from tests.test_pubsub import wait_for_listener


def url(room, path: str = "") -> str:
    return f"/api/v1/rooms/{room.id}/queue{path}"


def song(external_id: str = "111", **fields) -> dict:
    return {
        "external_id": external_id,
        "title": "Dancing Queen",
        "artist": "ABBA",
        "album_art_url": "https://example.com/art.jpg",
        "preview_url": "https://example.com/preview.m4a",
        "duration_ms": 230_000,
        **fields,
    }


async def test_queue_is_empty_for_new_room(client, make_room):
    room = await make_room()
    resp = await client.get(url(room))
    assert resp.status_code == 200
    assert resp.json() == []


async def test_queue_orders_by_score_then_added_first(
    client, make_room, make_queue_item, make_vote
):
    room = await make_room()
    now = datetime.now(UTC)
    first = await make_queue_item(room=room, added_at=now - timedelta(minutes=3))
    second = await make_queue_item(room=room, added_at=now - timedelta(minutes=2))
    popular = await make_queue_item(room=room, added_at=now - timedelta(minutes=1))
    hated = await make_queue_item(room=room, added_at=now - timedelta(minutes=4))
    await make_vote(item=popular, value=1)
    await make_vote(item=popular, value=1)
    await make_vote(item=hated, value=-1)

    body = (await client.get(url(room))).json()
    assert [i["id"] for i in body] == [popular.id, first.id, second.id, hated.id]
    assert [i["score"] for i in body] == [2, 0, 0, -1]
    assert body[0]["track"]["title"]
    assert body[0]["added_by"]["nickname"]


async def test_queue_only_shows_queued_songs_in_this_room(client, make_room, make_queue_item):
    room = await make_room()
    queued = await make_queue_item(room=room)
    for status in ("playing", "played", "removed"):
        await make_queue_item(room=room, status=status)
    await make_queue_item()  # another room

    body = (await client.get(url(room))).json()
    assert [i["id"] for i in body] == [queued.id]


async def test_top_of_queue_is_what_next_plays(
    client, make_room, make_queue_item, make_vote, auth_headers, make_host
):
    host = await make_host()
    room = await make_room(host=host)
    await make_queue_item(room=room)
    winner = await make_queue_item(room=room)
    await make_vote(item=winner, value=1)

    top = (await client.get(url(room))).json()[0]
    played = (await client.post(f"/api/v1/rooms/{room.id}/next", headers=auth_headers(host))).json()
    assert top["id"] == played["id"] == winner.id


async def test_queue_of_unknown_room_is_404(client):
    assert (await client.get("/api/v1/rooms/999999/queue")).status_code == 404


async def test_add_song(client, make_guest, auth_headers):
    guest = await make_guest(nickname="dj")
    room_id = guest.room_id

    resp = await client.post(
        f"/api/v1/rooms/{room_id}/queue", json=song(), headers=auth_headers(guest)
    )
    assert resp.status_code == 201
    body = resp.json()
    assert body["status"] == "queued"
    assert body["score"] == 0
    assert body["track"]["external_id"] == "111"
    assert body["track"]["title"] == "Dancing Queen"
    assert body["added_by"] == {"id": guest.id, "nickname": "dj"}

    queue = (await client.get(f"/api/v1/rooms/{room_id}/queue")).json()
    assert [i["id"] for i in queue] == [body["id"]]


async def test_same_song_in_two_rooms_shares_one_track(client, make_guest, auth_headers):
    a = await make_guest()
    b = await make_guest()
    first = await client.post(
        f"/api/v1/rooms/{a.room_id}/queue", json=song(), headers=auth_headers(a)
    )
    second = await client.post(
        f"/api/v1/rooms/{b.room_id}/queue",
        json=song(title="Dancing Queen (Remastered)"),
        headers=auth_headers(b),
    )
    assert first.status_code == second.status_code == 201
    assert first.json()["track"]["id"] == second.json()["track"]["id"]
    assert second.json()["track"]["title"] == "Dancing Queen (Remastered)"


async def test_adding_a_song_already_queued_is_409(client, make_room, make_guest, auth_headers):
    room = await make_room()
    a = await make_guest(room=room)
    b = await make_guest(room=room)
    assert (await client.post(url(room), json=song(), headers=auth_headers(a))).status_code == 201
    resp = await client.post(url(room), json=song(), headers=auth_headers(b))
    assert resp.status_code == 409


async def test_song_can_be_added_again_after_it_played(
    client, make_room, make_guest, make_track, make_queue_item, auth_headers
):
    room = await make_room()
    guest = await make_guest(room=room)
    track = await make_track(external_id="111")
    await make_queue_item(room=room, track=track, status="played")
    resp = await client.post(url(room), json=song("111"), headers=auth_headers(guest))
    assert resp.status_code == 201


async def test_add_requires_guest_login(client, make_room, make_host, auth_headers):
    host = await make_host()
    room = await make_room(host=host)
    assert (await client.post(url(room), json=song())).status_code == 401
    # hosts aren't guests, so they can't add songs
    resp = await client.post(url(room), json=song(), headers=auth_headers(host))
    assert resp.status_code == 401


async def test_add_rejects_guests_of_other_rooms(client, make_room, make_guest, auth_headers):
    room = await make_room()
    outsider = await make_guest()
    resp = await client.post(url(room), json=song(), headers=auth_headers(outsider))
    assert resp.status_code == 403


async def test_add_rejects_kicked_guests(client, make_guest, auth_headers):
    guest = await make_guest(is_kicked=True)
    resp = await client.post(
        f"/api/v1/rooms/{guest.room_id}/queue", json=song(), headers=auth_headers(guest)
    )
    assert resp.status_code == 403


async def test_add_to_locked_room_is_403(client, make_room, make_guest, auth_headers):
    room = await make_room(is_locked=True)
    guest = await make_guest(room=room)
    resp = await client.post(url(room), json=song(), headers=auth_headers(guest))
    assert resp.status_code == 403


@pytest.mark.parametrize(
    "room_fields",
    [
        {"closed_at": datetime.now(UTC)},
        {"expires_at": datetime.now(UTC) - timedelta(minutes=1)},
    ],
)
async def test_add_to_closed_or_expired_room_is_410(
    client, make_room, make_guest, auth_headers, room_fields
):
    room = await make_room(**room_fields)
    guest = await make_guest(room=room)
    resp = await client.post(url(room), json=song(), headers=auth_headers(guest))
    assert resp.status_code == 410


@pytest.mark.parametrize(
    "bad",
    [
        {"external_id": ""},
        {"title": ""},
        {"artist": "x" * 256},
        {"duration_ms": -1},
    ],
)
async def test_add_validates_song(client, make_guest, auth_headers, bad):
    guest = await make_guest()
    resp = await client.post(
        f"/api/v1/rooms/{guest.room_id}/queue", json=song(**bad), headers=auth_headers(guest)
    )
    assert resp.status_code == 422


async def test_guest_removes_own_song(client, make_room, make_guest, make_queue_item, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    item = await make_queue_item(room=room, added_by=guest)

    resp = await client.delete(url(room, f"/{item.id}"), headers=auth_headers(guest))
    assert resp.status_code == 204
    assert (await client.get(url(room))).json() == []


async def test_cannot_remove_someone_elses_song(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    item = await make_queue_item(room=room)
    other_guest = await make_guest(room=room)
    assert (await client.delete(url(room, f"/{item.id}"))).status_code == 401
    resp = await client.delete(url(room, f"/{item.id}"), headers=auth_headers(other_guest))
    assert resp.status_code == 403
    assert len((await client.get(url(room))).json()) == 1


async def test_cannot_remove_song_not_in_queue(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    guest = await make_guest(room=room)
    for status in ("playing", "played", "removed"):
        item = await make_queue_item(room=room, added_by=guest, status=status)
        resp = await client.delete(url(room, f"/{item.id}"), headers=auth_headers(guest))
        assert resp.status_code == 409


async def test_remove_song_from_another_room_is_404(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    guest = await make_guest(room=room)
    elsewhere = await make_queue_item()
    resp = await client.delete(url(room, f"/{elsewhere.id}"), headers=auth_headers(guest))
    assert resp.status_code == 404


async def vote(client, room, item, guest, value, auth_headers):
    return await client.put(
        url(room, f"/{item.id}/vote"), json={"value": value}, headers=auth_headers(guest)
    )


async def test_vote_up_down_and_clear(client, make_room, make_guest, make_queue_item, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    item = await make_queue_item(room=room)

    resp = await vote(client, room, item, guest, 1, auth_headers)
    assert resp.status_code == 200
    assert resp.json()["score"] == 1
    assert (await vote(client, room, item, guest, -1, auth_headers)).json()["score"] == -1
    assert (await vote(client, room, item, guest, 0, auth_headers)).json()["score"] == 0
    # clearing a vote you don't have is fine
    assert (await vote(client, room, item, guest, 0, auth_headers)).json()["score"] == 0


async def test_same_vote_twice_counts_once(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    guest = await make_guest(room=room)
    item = await make_queue_item(room=room)
    await vote(client, room, item, guest, 1, auth_headers)
    resp = await vote(client, room, item, guest, 1, auth_headers)
    assert resp.json()["score"] == 1


async def test_votes_from_different_guests_add_up(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    item = await make_queue_item(room=room)
    for value in (1, 1, -1, 1):
        guest = await make_guest(room=room)
        resp = await vote(client, room, item, guest, value, auth_headers)
    assert resp.json()["score"] == 2
    assert (await client.get(url(room))).json()[0]["score"] == 2


async def test_vote_reorders_queue(client, make_room, make_guest, make_queue_item, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    first = await make_queue_item(room=room)
    second = await make_queue_item(room=room)
    await vote(client, room, second, guest, 1, auth_headers)
    assert [i["id"] for i in (await client.get(url(room))).json()] == [second.id, first.id]


@pytest.mark.parametrize("value", [2, -2, "up", None])
async def test_vote_value_must_be_1_minus_1_or_0(
    client, make_room, make_guest, make_queue_item, auth_headers, value
):
    room = await make_room()
    guest = await make_guest(room=room)
    item = await make_queue_item(room=room)
    assert (await vote(client, room, item, guest, value, auth_headers)).status_code == 422


async def test_vote_requires_guest_of_this_room(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    item = await make_queue_item(room=room)
    resp = await client.put(url(room, f"/{item.id}/vote"), json={"value": 1})
    assert resp.status_code == 401
    outsider = await make_guest()
    assert (await vote(client, room, item, outsider, 1, auth_headers)).status_code == 403
    kicked = await make_guest(room=room, is_kicked=True)
    assert (await vote(client, room, item, kicked, 1, auth_headers)).status_code == 403


async def test_vote_on_song_not_queued_is_409(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room()
    guest = await make_guest(room=room)
    for status in ("playing", "played", "removed"):
        item = await make_queue_item(room=room, status=status)
        assert (await vote(client, room, item, guest, 1, auth_headers)).status_code == 409


async def test_vote_on_unknown_song_is_404(client, make_room, make_guest, auth_headers):
    room = await make_room()
    guest = await make_guest(room=room)
    resp = await client.put(
        url(room, "/999999/vote"), json={"value": 1}, headers=auth_headers(guest)
    )
    assert resp.status_code == 404


async def test_vote_in_closed_room_is_410(
    client, make_room, make_guest, make_queue_item, auth_headers
):
    room = await make_room(closed_at=datetime.now(UTC))
    guest = await make_guest(room=room)
    item = await make_queue_item(room=room)
    assert (await vote(client, room, item, guest, 1, auth_headers)).status_code == 410


async def test_add_vote_and_remove_publish_queue_updated(
    client, redis, make_room, make_guest, auth_headers
):
    # pub/sub channels are shared across redis DBs, so use an id nothing else uses
    room = await make_room(id=900_101)
    guest = await make_guest(room=room)

    async with aclosing(subscribe(redis, room.id)) as events:
        first = asyncio.ensure_future(anext(events))
        await wait_for_listener(redis, room.id)

        resp = await client.post(url(room), json=song(), headers=auth_headers(guest))
        item_url = url(room, f"/{resp.json()['id']}")
        await client.put(f"{item_url}/vote", json={"value": 1}, headers=auth_headers(guest))
        await client.delete(item_url, headers=auth_headers(guest))

        received = [await asyncio.wait_for(first, timeout=2)]
        for _ in range(2):
            received.append(await asyncio.wait_for(anext(events), timeout=2))
    assert received == [{"type": "queue_updated"}] * 3
