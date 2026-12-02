"""Song search endpoint, backed by the iTunes Search API."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from redis.asyncio import Redis

from app.core.redis import get_redis
from app.core.security import get_current_guest
from app.schemas.tracks import TrackSearchResult
from app.services import itunes
from app.services.itunes import ITunesUnavailableError

router = APIRouter(prefix="/tracks", tags=["tracks"])


@router.get(
    "/search",
    response_model=list[TrackSearchResult],
    dependencies=[Depends(get_current_guest)],  # guests only: protects our iTunes rate limit
)
async def search_tracks(
    q: str = Query(min_length=1, max_length=100, pattern=r"\S"), redis: Redis = Depends(get_redis)
):
    """Search songs via the iTunes Search API. Results are cached in Redis.

    Guests only: 401 without a guest token, 403 if kicked. Only songs with a 30-second
    preview are returned. 422 if q is blank or over 100 characters, 502 if iTunes is down.
    """
    try:
        return await itunes.search(redis, q)
    except ITunesUnavailableError:
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY, "Song search is unavailable, please try again"
        ) from None
