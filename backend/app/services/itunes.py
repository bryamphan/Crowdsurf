"""Song search through the iTunes Search API, cached in Redis.

No API key is needed. Results are cached for SEARCH_CACHE_TTL seconds so a room full of
guests searching the same thing doesn't hit iTunes' rate limit.
"""

import logging

import httpx
from pydantic import TypeAdapter
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import get_settings
from app.schemas.tracks import TrackSearchResult

ITUNES_SEARCH_URL = "https://itunes.apple.com/search"
ITUNES_LOOKUP_URL = "https://itunes.apple.com/lookup"
SEARCH_LIMIT = 25  # results per search
TIMEOUT_SECONDS = 5.0

logger = logging.getLogger(__name__)

_results = TypeAdapter(list[TrackSearchResult])


class ITunesUnavailableError(Exception):
    """iTunes didn't answer, or answered with an error or something we can't read."""


def cache_key(query: str) -> str:
    """'  Taylor   SWIFT ' and 'taylor swift' share one cache entry."""
    return "search:" + " ".join(query.lower().split())


def _to_result(item: dict) -> TrackSearchResult | None:
    """Turn one iTunes result into ours. None if it's missing what we need to play it."""
    if item.get("trackId") is None or not item.get("previewUrl"):
        return None  # without a preview there's nothing for the host to play
    return TrackSearchResult(
        external_id=str(item["trackId"]),
        title=item.get("trackName") or "Unknown title",
        artist=item.get("artistName") or "Unknown artist",
        album_art_url=item.get("artworkUrl100"),
        preview_url=item["previewUrl"],
        duration_ms=item.get("trackTimeMillis"),
    )


async def _fetch(url: str, params: dict) -> list[TrackSearchResult]:
    """GET an iTunes endpoint and convert the playable songs. No caching here."""
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS) as client:
            resp = await client.get(url, params=params)
            resp.raise_for_status()
            items = resp.json().get("results", [])
    except (httpx.HTTPError, ValueError, AttributeError) as e:
        raise ITunesUnavailableError from e
    return [r for item in items if isinstance(item, dict) and (r := _to_result(item))]


async def fetch_from_itunes(query: str) -> list[TrackSearchResult]:
    """Ask iTunes for songs matching the query."""
    params = {"term": query, "media": "music", "entity": "song", "limit": SEARCH_LIMIT}
    return await _fetch(ITUNES_SEARCH_URL, params)


async def lookup(external_id: str) -> TrackSearchResult | None:
    """One song by its iTunes id, straight from iTunes (so the details can be trusted).

    None if iTunes doesn't know that id, it isn't a song, or it has no preview.
    Raises ITunesUnavailableError if iTunes is down.
    """
    results = await _fetch(ITUNES_LOOKUP_URL, {"id": external_id})
    return next((r for r in results if r.external_id == external_id), None)


async def search(redis: Redis, query: str) -> list[TrackSearchResult]:
    """Search songs, answering from the Redis cache when we can.

    The cache is only a speed-up: if Redis is down, we ask iTunes directly instead of
    failing (the same approach as services/pubsub.py).
    """
    key = cache_key(query)
    try:
        cached = await redis.get(key)
    except RedisError:
        logger.warning("Search cache unavailable, asking iTunes directly", exc_info=True)
        cached = None
    if cached is not None:
        return _results.validate_json(cached)

    results = await fetch_from_itunes(query)
    try:
        await redis.set(key, _results.dump_json(results), ex=get_settings().search_cache_ttl)
    except RedisError:
        logger.warning("Couldn't cache search results", exc_info=True)
    return results
