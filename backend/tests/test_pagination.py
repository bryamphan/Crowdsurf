"""Pagination on the list endpoints: queue, guests, and history take ?limit= and ?offset=."""

from datetime import UTC, datetime, timedelta

import pytest

from app.core.pagination import DEFAULT_LIMIT, MAX_LIMIT

ROOMS = "/api/v1/rooms"


def ids(body: list[dict]) -> list[int]:
    return [item["id"] for item in body]


async def queue_of(make_room, make_queue_item, make_vote, n: int):
    """A room with n queued songs, each with a different score so the order is fixed.

    Returns the room and the ids in ranked order (highest score first).
    """
    room = await make_room()
    items = []
    for score in range(n):
        item = await make_queue_item(room=room)
        for _ in range(score):
            await make_vote(item=item, value=1)
        items.append(item)
    return room, [item.id for item in reversed(items)]


async def history_of(make_room, make_queue_item, n: int):
    """A room with n played songs. Returns the room and the ids, most recent first."""
    room = await make_room()
    now = datetime.now(UTC)
    items = [
        await make_queue_item(room=room, status="played", played_at=now - timedelta(minutes=i))
        for i in range(n)
    ]
    return room, [item.id for item in items]


async def guests_of(make_room, make_guest, n: int):
    """A room with n guests. Returns the room and the ids in join order."""
    room = await make_room()
    guests = [await make_guest(room=room) for _ in range(n)]
    return room, [guest.id for guest in guests]


# --- each endpoint pages the same way ---------------------------------------------


async def test_queue_pages_in_ranked_order(client, make_room, make_queue_item, make_vote):
    room, ranked = await queue_of(make_room, make_queue_item, make_vote, 5)
    url = f"{ROOMS}/{room.id}/queue"

    assert ids((await client.get(url)).json()) == ranked
    assert ids((await client.get(url, params={"limit": 2})).json()) == ranked[:2]
    assert ids((await client.get(url, params={"limit": 2, "offset": 2})).json()) == ranked[2:4]
    assert ids((await client.get(url, params={"limit": 2, "offset": 4})).json()) == ranked[4:]
    assert (await client.get(url, params={"offset": 5})).json() == []


async def test_history_pages_most_recent_first(client, make_room, make_queue_item):
    room, recent_first = await history_of(make_room, make_queue_item, 5)
    url = f"{ROOMS}/{room.id}/history"

    assert ids((await client.get(url)).json()) == recent_first
    assert ids((await client.get(url, params={"limit": 3})).json()) == recent_first[:3]
    assert ids((await client.get(url, params={"limit": 3, "offset": 3})).json()) == recent_first[3:]
    assert (await client.get(url, params={"offset": 5})).json() == []


async def test_guests_page_in_join_order(client, make_room, make_guest):
    room, join_order = await guests_of(make_room, make_guest, 5)
    url = f"{ROOMS}/{room.id}/guests"

    assert ids((await client.get(url)).json()) == join_order
    assert ids((await client.get(url, params={"limit": 2})).json()) == join_order[:2]
    assert ids((await client.get(url, params={"limit": 2, "offset": 2})).json()) == join_order[2:4]
    assert ids((await client.get(url, params={"limit": 2, "offset": 4})).json()) == join_order[4:]
    assert (await client.get(url, params={"offset": 5})).json() == []


async def test_walking_every_page_gives_the_whole_list(client, make_room, make_guest):
    room, join_order = await guests_of(make_room, make_guest, 7)
    url = f"{ROOMS}/{room.id}/guests"

    seen, offset = [], 0
    while True:
        page = (await client.get(url, params={"limit": 3, "offset": offset})).json()
        if not page:
            break
        seen += ids(page)
        offset += 3
    assert seen == join_order
    assert offset == 9  # pages of 3, 3, 1, then an empty page


# --- defaults and limits ----------------------------------------------------------


async def test_default_page_is_fifty(client, make_room, make_guest):
    room, join_order = await guests_of(make_room, make_guest, DEFAULT_LIMIT + 5)
    body = (await client.get(f"{ROOMS}/{room.id}/guests")).json()
    assert len(body) == DEFAULT_LIMIT
    assert ids(body) == join_order[:DEFAULT_LIMIT]


async def test_offset_past_the_end_is_an_empty_page_not_an_error(client, make_room, make_guest):
    room, _ = await guests_of(make_room, make_guest, 2)
    resp = await client.get(f"{ROOMS}/{room.id}/guests", params={"offset": 1000})
    assert resp.status_code == 200
    assert resp.json() == []


@pytest.mark.parametrize("path", ["queue", "guests", "history"])
@pytest.mark.parametrize(
    "params",
    [
        {"limit": 0},
        {"limit": -1},
        {"limit": MAX_LIMIT + 1},
        {"offset": -1},
        {"limit": "ten"},
        {"offset": "1.5"},
    ],
)
async def test_bad_paging_values_are_422(client, make_room, path, params):
    room = await make_room()
    resp = await client.get(f"{ROOMS}/{room.id}/{path}", params=params)
    assert resp.status_code == 422
    body = resp.json()
    assert set(body) == {"detail"}  # same error shape as every other error
    assert "query." + next(iter(params)) in body["detail"]  # names the parameter


async def test_max_limit_is_accepted(client, make_room):
    room = await make_room()
    resp = await client.get(f"{ROOMS}/{room.id}/guests", params={"limit": MAX_LIMIT})
    assert resp.status_code == 200


async def test_paging_an_unknown_room_is_still_404(client):
    for path in ("queue", "guests", "history"):
        resp = await client.get(f"{ROOMS}/999999/{path}", params={"limit": 5, "offset": 0})
        assert resp.status_code == 404, path
