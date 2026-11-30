"""Response shape for song search results."""

from pydantic import BaseModel


class TrackSearchResult(BaseModel):
    """One song from the iTunes Search API.

    Same fields as the tracks table, minus our own id: a search result isn't saved until
    someone adds it to a queue. Send external_id back when adding it.
    """

    external_id: str
    title: str
    artist: str
    album_art_url: str | None
    preview_url: str | None
    duration_ms: int | None
