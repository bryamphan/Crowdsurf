"""Load sample data, so you can try the API without building a party by hand.

Run from backend/ with the databases up (`docker compose up db redis`) and the
migrations applied:

    alembic upgrade head
    python seed.py            # create the demo party
    python seed.py --reset    # throw the demo party away and create it again

It creates one host, one open room with the join code PARTY7, four guests, a queue of
songs with votes on them, one song playing, and two that already played (so history
has something in it). It prints the host login, a host token, and every guest's token,
ready to paste into curl or the "Authorize" button at http://localhost:8000/docs.

Guest tokens are only shown when they're created (the database stores just their
hash), which is why running it twice tells you to use --reset instead.

The seed goes through the same service code as the API wherever it can (bcrypt for the
host password, hashed guest tokens, the one-open-room rule), so what it creates looks
exactly like data the API would have made. The songs are sample rows, not real iTunes
results: adding a new song through POST /rooms/{id}/queue still looks the song up on
iTunes like normal.
"""

import argparse
import asyncio
import sys
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.db import SessionLocal, engine
from app.core.security import create_host_token
from app.models import Guest, Host, QueueItem, Room, Track
from app.services.auth import register_host
from app.services.guests import join_room
from app.services.queue import vote
from app.services.rooms import create_room

HOST_EMAIL = "dj@crowdsurf.app"
HOST_PASSWORD = "demo-password-123"
JOIN_CODE = "PARTY7"  # only characters from services/join_codes.py ALPHABET

GUEST_NICKNAMES = ["maya", "leo", "sam", "priya"]

# Sample songs. The external ids are made up (iTunes ids are plain numbers, so these
# pass the API's validation) and the art and preview URLs are left empty.
SAMPLE_TRACKS = [
    {"external_id": "900000001", "title": "Neon Tide", "artist": "The Lanterns", "ms": 214000},
    {"external_id": "900000002", "title": "Rooftop Summer", "artist": "Juno Vale", "ms": 187000},
    {"external_id": "900000003", "title": "Static Hearts", "artist": "Pale Motors", "ms": 241000},
    {
        "external_id": "900000004",
        "title": "Midnight Bus",
        "artist": "Cora Keys",
        "ms": 198000,
    },
    {"external_id": "900000005", "title": "Glass Orbit", "artist": "Halcyon Dept.", "ms": 263000},
    {"external_id": "900000006", "title": "Late Reply", "artist": "Juno Vale", "ms": 176000},
    {"external_id": "900000007", "title": "Paper Planets", "artist": "The Lanterns", "ms": 205000},
    {"external_id": "900000008", "title": "Slow Bloom", "artist": "Mira Ashe", "ms": 229000},
]

# What the party looks like when the seed is done. Songs are listed in SAMPLE_TRACKS
# order; "votes" maps a guest (by position in GUEST_NICKNAMES) to +1 or -1.
PLAYED = [0, 1]  # already played, oldest first: these show up in /history
PLAYING = 2  # the song on right now
QUEUED = {  # still in the queue, with who voted on them
    3: {0: 1, 1: 1, 2: 1},  # score 3: up next
    4: {0: 1, 3: 1},  # score 2
    5: {1: -1, 2: 1},  # score 0
    6: {},  # score 0, added later than the one above so it sorts after it
    7: {0: -1, 1: -1, 3: -1},  # score -3
}


class AlreadySeededError(Exception):
    """The demo host already exists. Use --reset to rebuild the demo data."""


@dataclass
class SeedResult:
    host: Host
    host_token: str
    room: Room
    guests: list[tuple[Guest, str]] = field(default_factory=list)  # (guest, raw token)
    queued: int = 0
    playing: int = 0
    played: int = 0


async def seed(session: AsyncSession) -> SeedResult:
    """Create the demo party. AlreadySeededError if it was created before."""
    if await session.scalar(select(Host).where(Host.email == HOST_EMAIL)) is not None:
        raise AlreadySeededError

    host = await register_host(session, HOST_EMAIL, HOST_PASSWORD)
    room = await create_room(session, host, mode="vote")
    room.join_code = JOIN_CODE  # a fixed code, so the README's curl examples work as written
    await session.commit()

    result = SeedResult(host=host, host_token=create_host_token(host.id), room=room)
    for nickname in GUEST_NICKNAMES:
        result.guests.append(await join_room(session, room, nickname))
    guests = [guest for guest, _ in result.guests]

    tracks = [
        Track(
            external_id=t["external_id"],
            title=t["title"],
            artist=t["artist"],
            album_art_url=None,
            preview_url=None,
            duration_ms=t["ms"],
        )
        for t in SAMPLE_TRACKS
    ]
    session.add_all(tracks)
    await session.flush()  # so the tracks have ids

    # Spread added_at out so the queue order is stable: ties on score go to the song
    # that was added first.
    now = datetime.now(UTC)
    added_at = now - timedelta(minutes=30)

    def item(track_index: int, guest_index: int, **fields) -> QueueItem:
        nonlocal added_at
        added_at += timedelta(minutes=1)
        return QueueItem(
            room_id=room.id,
            track_id=tracks[track_index].id,
            added_by_guest_id=guests[guest_index].id,
            added_at=added_at,
            **fields,
        )

    for n, track_index in enumerate(PLAYED):
        played_at = now - timedelta(minutes=4 * (len(PLAYED) - n) + 3)
        session.add(item(track_index, n % len(guests), status="played", played_at=played_at))
    session.add(item(PLAYING, 1, status="playing", played_at=now - timedelta(minutes=3)))
    queued = {}
    for track_index in QUEUED:
        queued[track_index] = item(track_index, track_index % len(guests), status="queued")
        session.add(queued[track_index])
    await session.commit()

    for track_index, votes in QUEUED.items():
        for guest_index, value in votes.items():
            await vote(session, room.id, queued[track_index].id, guests[guest_index], value)

    result.played = len(PLAYED)
    result.playing = 1
    result.queued = len(QUEUED)
    return result


async def reset(session: AsyncSession) -> bool:
    """Delete the demo party. Returns whether there was one to delete.

    Deleting the host cascades to its rooms, guests, queue items, and votes. The sample
    tracks are removed too, unless a song from another room still points at one.
    """
    host = await session.scalar(select(Host).where(Host.email == HOST_EMAIL))
    if host is None:
        return False
    await session.delete(host)
    await session.flush()
    still_used = select(QueueItem.track_id)
    await session.execute(
        delete(Track).where(
            Track.external_id.in_([t["external_id"] for t in SAMPLE_TRACKS]),
            Track.id.not_in(still_used),
        )
    )
    await session.commit()
    # The cascade happened in the database, so forget anything this session still
    # remembers about the deleted rooms, guests, and songs.
    session.expire_all()
    return True


def _print_summary(result: SeedResult) -> None:
    base = "http://localhost:8000/api/v1"
    guest_token = result.guests[0][1]
    print("Seeded the demo party.\n")
    print(f"  Host login   {HOST_EMAIL} / {HOST_PASSWORD}")
    print(f"  Host token   {result.host_token}")
    print(f"  Room         id {result.room.id}, join code {result.room.join_code}")
    print(
        f"  Queue        {result.queued} queued, {result.playing} playing, {result.played} played"
    )
    print("  Guests       nickname  id   token")
    for guest, token in result.guests:
        print(f"               {guest.nickname:<9} {guest.id:<4} {token}")
    print("\nTry it:")
    print(f"  curl {base}/rooms/{result.room.join_code}")
    print(f"  curl {base}/rooms/{result.room.id}/queue")
    print(f'  curl -H "Authorization: Bearer {guest_token}" "{base}/tracks/search?q=lanterns"')
    print(
        f'  curl -X POST -H "Authorization: Bearer {result.host_token}" '
        f"{base}/rooms/{result.room.id}/next"
    )
    print("\nTokens are shown only now. Run `python seed.py --reset` to get new ones.")


async def main(do_reset: bool) -> int:
    try:
        async with SessionLocal() as session:
            if do_reset:
                removed = await reset(session)
                print("Removed the old demo party." if removed else "No demo party to remove.")
            try:
                result = await seed(session)
            except AlreadySeededError:
                print(
                    "The demo party already exists. Run `python seed.py --reset` to rebuild it "
                    "(guest tokens are only shown when they're created).",
                    file=sys.stderr,
                )
                return 1
            _print_summary(result)
            return 0
    finally:
        await engine.dispose()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Load sample data into the database.")
    parser.add_argument(
        "--reset", action="store_true", help="delete the demo party first, then create it again"
    )
    args = parser.parse_args()
    sys.exit(asyncio.run(main(args.reset)))
