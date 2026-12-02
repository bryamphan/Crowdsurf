"""Song search: iTunes results, filtering, caching, and errors.

Every test fakes iTunes with http_mock, so no real request ever leaves the machine.
"""

import httpx
import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.services.itunes import ITUNES_SEARCH_URL, cache_key

SEARCH = "/api/v1/tracks/search"


@pytest.fixture(autouse=True)
async def logged_in(client, make_guest, auth_headers):
    """Search needs a guest token, so every request in this file is sent as a guest."""
    client.headers.update(auth_headers(await make_guest()))


def itunes_song(track_id=1, **overrides) -> dict:
    """One result the way iTunes returns it (only the fields we read)."""
    song = {
        "trackId": track_id,
        "trackName": f"Song {track_id}",
        "artistName": "Some Artist",
        "artworkUrl100": f"https://example.com/art/{track_id}.jpg",
        "previewUrl": f"https://example.com/preview/{track_id}.m4a",
        "trackTimeMillis": 200_000,
    }
    song.update(overrides)
    return song


async def test_search_returns_songs(client, http_mock):
    route = http_mock.get(ITUNES_SEARCH_URL).respond(json={"results": [itunes_song(42)]})
    resp = await client.get(SEARCH, params={"q": "daft punk"})
    assert resp.status_code == 200
    assert resp.json() == [
        {
            "external_id": "42",
            "title": "Song 42",
            "artist": "Some Artist",
            "album_art_url": "https://example.com/art/42.jpg",
            "preview_url": "https://example.com/preview/42.m4a",
            "duration_ms": 200_000,
        }
    ]
    sent = route.calls.last.request.url.params
    assert sent["term"] == "daft punk"
    assert sent["media"] == "music" and sent["entity"] == "song"


async def test_search_skips_songs_without_preview_or_id(client, http_mock):
    http_mock.get(ITUNES_SEARCH_URL).respond(
        json={
            "results": [
                itunes_song(1),
                itunes_song(2, previewUrl=None),
                {k: v for k, v in itunes_song(3).items() if k != "trackId"},
                "not a song",
            ]
        }
    )
    resp = await client.get(SEARCH, params={"q": "x"})
    assert [t["external_id"] for t in resp.json()] == ["1"]


async def test_search_fills_in_missing_optional_fields(client, http_mock):
    song = {"trackId": 7, "previewUrl": "https://example.com/p.m4a"}
    http_mock.get(ITUNES_SEARCH_URL).respond(json={"results": [song]})
    body = (await client.get(SEARCH, params={"q": "x"})).json()
    assert body[0]["title"] == "Unknown title" and body[0]["artist"] == "Unknown artist"
    assert body[0]["album_art_url"] is None and body[0]["duration_ms"] is None


async def test_search_no_results(client, http_mock):
    http_mock.get(ITUNES_SEARCH_URL).respond(json={"results": []})
    resp = await client.get(SEARCH, params={"q": "asdfghjkl"})
    assert resp.status_code == 200 and resp.json() == []


async def test_search_is_cached(client, http_mock, redis):
    route = http_mock.get(ITUNES_SEARCH_URL).respond(json={"results": [itunes_song(1)]})
    first = await client.get(SEARCH, params={"q": "Daft Punk"})
    second = await client.get(SEARCH, params={"q": "  daft   PUNK "})  # same search
    assert first.json() == second.json()
    assert route.call_count == 1
    assert await redis.ttl(cache_key("daft punk")) > 0  # expires on its own


async def test_different_searches_are_cached_separately(client, http_mock):
    route = http_mock.get(ITUNES_SEARCH_URL).respond(json={"results": []})
    await client.get(SEARCH, params={"q": "one"})
    await client.get(SEARCH, params={"q": "two"})
    assert route.call_count == 2


async def test_search_requires_q(client):
    assert (await client.get(SEARCH)).status_code == 422
    assert (await client.get(SEARCH, params={"q": ""})).status_code == 422
    assert (await client.get(SEARCH, params={"q": "   "})).status_code == 422
    assert (await client.get(SEARCH, params={"q": "x" * 101})).status_code == 422


async def test_itunes_error_is_502_and_not_cached(client, http_mock, redis):
    http_mock.get(ITUNES_SEARCH_URL).respond(status_code=503)
    assert (await client.get(SEARCH, params={"q": "x"})).status_code == 502
    assert await redis.get(cache_key("x")) is None


async def test_itunes_timeout_is_502(client, http_mock):
    http_mock.get(ITUNES_SEARCH_URL).mock(side_effect=httpx.ConnectTimeout("too slow"))
    assert (await client.get(SEARCH, params={"q": "x"})).status_code == 502


async def test_itunes_garbage_is_502(client, http_mock):
    http_mock.get(ITUNES_SEARCH_URL).respond(text="<html>not json</html>")
    assert (await client.get(SEARCH, params={"q": "x"})).status_code == 502


async def test_search_works_when_redis_is_down(client, http_mock, redis, monkeypatch):
    """The cache is only a speed-up: without Redis we still answer, straight from iTunes."""

    async def redis_down(*args, **kwargs):
        raise RedisConnectionError("Redis is down")

    monkeypatch.setattr(redis, "get", redis_down)
    monkeypatch.setattr(redis, "set", redis_down)
    http_mock.get(ITUNES_SEARCH_URL).respond(json={"results": [itunes_song(1)]})
    resp = await client.get(SEARCH, params={"q": "x"})
    assert resp.status_code == 200 and [t["external_id"] for t in resp.json()] == ["1"]


async def test_search_requires_guest_token(client):
    del client.headers["Authorization"]
    assert (await client.get(SEARCH, params={"q": "x"})).status_code == 401


async def test_kicked_guest_cannot_search(client, make_guest, auth_headers):
    kicked = await make_guest(is_kicked=True)
    resp = await client.get(SEARCH, params={"q": "x"}, headers=auth_headers(kicked))
    assert resp.status_code == 403
