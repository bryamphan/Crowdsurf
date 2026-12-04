# Crowdsurf

A party playlist API where your guests vote on what plays next.

Every house party has the same problem: one person has the aux and everyone else is stuck with their music. With Crowdsurf, the host opens a room and puts a QR code up on the TV. Guests scan it, pick a nickname, and add songs from their phones. Anyone can upvote or downvote what's in the queue, and the order updates live on every screen. The host's laptop just plays whatever is on top.

## Tech Stack

- Backend: FastAPI (Python)
- Database: PostgreSQL
- Cache and pub/sub: Redis
- Real-time updates: WebSockets
- Music data: iTunes Search API (search and 30-second previews)
- Local dev: Docker Compose

## Design

Postgres is our source of truth for everything, including the order of the queue. A song's score is the sum of its votes, calculated by the database whenever the queue is read, so it can never drift out of sync. At party scale (dozens of guests, about a hundred songs) that sort is effectively instant.

Redis carries the things that don't need to be stored permanently:

- **Live updates.** When someone adds a song, votes, the host skips, or the host ends the party, the server publishes an event to a `room:{id}` channel. Every API server subscribed to that channel pushes it to the phones connected to it over WebSockets. This is what lets us run more than one API server behind a load balancer.
- **Search cache.** iTunes search results are cached for an hour, so a room full of guests searching doesn't hit iTunes' rate limit.

Rooms expire 12 hours after they're created.

## API

Endpoints are all under `/api/v1`. Once the server is running, FastAPI serves interactive docs at `/docs`.

```
Auth (hosts)
  POST    /auth/signup                      create a host account, returns a token
  POST    /auth/login                       log in, returns a token
  GET     /auth/me                          the logged-in host

Rooms
  POST    /rooms                            create a room (host)
  GET     /rooms/current                    the logged-in host's open room (host)
  GET     /rooms/{code}                     look up a room by join code (anyone)
  PATCH   /rooms/{id}                       change settings (lock, mode) (host)
  DELETE  /rooms/{id}                       close the room (host)

Guests
  POST    /rooms/{code}/join                join and get a guest token
  GET     /rooms/{id}/guests                list guests
  DELETE  /rooms/{id}/guests/{guestId}      kick a guest (host)

Search
  GET     /tracks/search?q=                 search songs (cached)

Queue and votes
  GET     /rooms/{id}/queue                 ranked queue
  POST    /rooms/{id}/queue                 add a song
  DELETE  /rooms/{id}/queue/{itemId}        remove a song (host, or the guest who added it)
  PUT     /rooms/{id}/queue/{itemId}/vote   vote 1, -1, or 0

Playback
  POST    /rooms/{id}/next                  skip to the next song (host)
  GET     /rooms/{id}/now-playing
  GET     /rooms/{id}/history

Live updates
  WS      /rooms/{id}/stream
```

Host-only endpoints need `Authorization: Bearer <token>` with the token from signup or login. Guest endpoints use the guest token returned by `POST /rooms/{code}/join` the same way.

Voting is a `PUT` on purpose. Sending the same vote twice doesn't count twice, and sending `0` takes your vote back.

Locking a room (`PATCH /rooms/{id}` with `{"is_locked": true}`) only stops new people from joining: `POST /rooms/{code}/join` returns `403`. Guests already inside can still add, vote on, and remove songs. Since a join code can be texted or screenshotted, locking is also what keeps a kicked guest from rejoining under a new nickname.

Adding a song returns `409` if it's already queued or playing. Removing a song is the one endpoint that takes either token: the room's host can remove any queued song, and a guest can remove only songs they added. Anyone else gets `403`.

### Live updates

Connect a WebSocket to `/api/v1/rooms/{id}/stream` (no login needed). The server sends small JSON messages that say something changed, and the app re-fetches whatever it needs:

```
{"type": "queue_updated"}   a song was added, removed, or voted on   → re-fetch the queue
{"type": "now_playing"}     the host skipped to the next song         → re-fetch now-playing and the queue
{"type": "room_closed"}     the host ended the party                  → show "party ended"
```

If the room doesn't exist, the connection is closed with code `4404`; if it's closed or expired, `4410`. If live updates stop working on the server (Redis went down), it closes with `1011`, and the app should reconnect.

## Data Model

Six tables: `hosts`, `rooms`, `guests`, `tracks`, `queue_items`, and `votes`.

- `votes` has a composite primary key on `(guest_id, queue_item_id)`, which is what enforces one vote per guest per song.
- `rooms.join_code` is unique, since that's what's in the QR code.
- Join codes are 6 characters, letters and digits, leaving out look-alikes like `0`/`O` and `1`/`I`/`L`.
- A host can have only one open room at a time, enforced by a partial unique index on `rooms(host_id)` where `closed_at` is null. Creating a second one returns `409`.
- Guest tokens are stored hashed using SHA-256.
- Host passwords are stored hashed using bcrypt.
- A queue item moves through `queued` → `playing` → `played`, or gets marked `removed`.
- Closing a room sets `rooms.closed_at` instead of deleting the row, so its guests, queue, and history are kept.
- Nicknames are unique per room: two guests in the same room can't share one, but different rooms can.

## Running Crowdsurf

You'll need Docker and Python 3.12 or newer.

1. Create your settings file:

   ```bash
   cp .env.example .env
   ```

2. Generate a secret:

   ```bash
   python3 -c "import secrets; print(secrets.token_urlsafe(48))"
   ```

3. Open `.env` and paste the result right after `JWT_SECRET=`, with no spaces.

4. Start everything:

   ```bash
   docker compose up --build
   ```

### Load sample data

`backend/seed.py` fills the database with a demo party so you can try every endpoint right away: a host, an open room with the join code `PARTY7`, four guests, a ranked queue with votes, a song playing, and two in the history.

```bash
docker compose exec api python seed.py          # with Docker
python seed.py                                  # without Docker, from backend/ with .venv active
```

It prints the host login (`dj@crowdsurf.app` / `demo-password-123`), a host token, and a token for each guest. Paste a token into the "Authorize" button at `/docs`, or send it as `Authorization: Bearer <token>` with curl. Guest tokens are only shown when they're created, so to get fresh ones, rebuild the demo party:

```bash
python seed.py --reset
```

The sample songs are made-up rows, not iTunes results; adding a new song through the API still searches iTunes as normal.

## Additional Features TBA:

Planned once the working prototype is done (after our deadline):

- Per-guest vote rate limiting (Redis counters)
- Rooms that close after a period of inactivity instead of a fixed 12 hours
- A two-server demo: a vote on one API server reaching a phone connected to the other
- More room modes besides voting
- Full-length playback through Apple MusicKit
- Security hardening, such as refusing to start with the default `JWT_SECRET`

## Team

- Bryan Pham
- Leila De Belen
- Justin Cox
- Roberto Chavez
