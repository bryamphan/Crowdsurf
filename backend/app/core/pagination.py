"""Pagination for the list endpoints: `?limit=` and `?offset=`.

Every list endpoint (queue, guests, history) takes the same two query parameters, so
they're declared once here and each router adds them with `Depends(page_params)`.

    GET /rooms/1/queue?limit=20            the first 20 songs
    GET /rooms/1/queue?limit=20&offset=20  the next 20

Limit and offset is the right kind of pagination for Crowdsurf. A room's lists are
small (dozens of guests, about a hundred songs), so skipping rows is cheap, and the
queue is re-sorted on every vote, so there's no stable key to page from anyway. A
service with millions of rows would switch to keyset pagination ("everything after
id X") so page 1000 doesn't scan 999 pages first.
"""

from dataclasses import dataclass

from fastapi import Query

DEFAULT_LIMIT = 50
MAX_LIMIT = 100


@dataclass(frozen=True)
class Page:
    limit: int
    offset: int


def page_params(
    limit: int = Query(DEFAULT_LIMIT, ge=1, le=MAX_LIMIT, description="How many to return"),
    offset: int = Query(0, ge=0, description="How many to skip"),
) -> Page:
    """The `?limit=&offset=` query parameters, validated. Out-of-range values are a 422."""
    return Page(limit=limit, offset=offset)
