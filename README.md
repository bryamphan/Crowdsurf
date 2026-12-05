# Crowdsurf

A crowd-voted party playlist where your guests can vote on what plays next.

## Running Crowdsurf

You'll need Docker and Python 3.12 or newer. Make sure Docker is running, then:

```bash
python3 setup_env.py
docker compose up --build
```

In a second terminal, load the sample data and run the tests:

```bash
docker compose exec api python seed.py
docker compose exec api pytest
```

### Running Crowdsurf a with virtual environment

This runs the API on your computer and uses Docker only for the databases. If the Docker setup above is still running, stop it first with `Ctrl+C`.

From the main folder:

```bash
python3 setup_env.py
docker compose up -d --wait db redis
cd backend
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
alembic upgrade head
python seed.py --reset
uvicorn app.main:app
```

`requirements-dev.txt` installs everything in `requirements.txt`, plus the test tools.

To run the tests, open a second terminal in `backend/`:

```bash
source .venv/bin/activate
pytest
```

### Loading Sample Data

`backend/seed.py` fills the database with a demo party so you can try every endpoint right away: a host, an open room with the join code `PARTY7`, four guests, a ranked queue with votes, a song playing, and two in the history.

```bash
docker compose exec api python seed.py          # with Docker
python seed.py                                  # without Docker, from backend/ with .venv active
```

It prints the host login (`dj@crowdsurf.app` / `demo-password-123`), a host token, and a token for each guest. Paste a token into the "Authorize" button at `/docs`, or send it as `Authorization: Bearer <token>` with curl. Guest tokens are only shown when they're created, so to get fresh ones, rebuild the demo party:

```bash
docker compose exec api python seed.py --reset
```

The sample songs are made-up rows, not iTunes results; adding a new song through the API still searches iTunes as normal.

## API

Every route is under `/api/v1`. With the server running, FastAPI's interactive docs are at http://localhost:8000/docs, where you can try each endpoint from the browser.

### Endpoints

| Method | Path | Who | What it does |
|--------|------|-----|--------------|
| `GET` | `/health` | anyone | the process is up |
| `GET` | `/health/ready` | anyone | Postgres and Redis are reachable |
| `POST` | `/auth/signup` | anyone | create a host account, returns a token |
| `POST` | `/auth/login` | anyone | log in, returns a token |
| `GET` | `/auth/me` | host | the logged-in host |
| `POST` | `/rooms` | host | open a room (one open room per host) |
| `GET` | `/rooms/current` | host | the host's open room |
| `GET` | `/rooms/{code}` | anyone | look up a room by its join code |
| `PATCH` | `/rooms/{id}` | host | lock or unlock, change the mode |
| `DELETE` | `/rooms/{id}` | host | close the room |
| `POST` | `/rooms/{code}/join` | anyone | join with a nickname, returns a guest token |
| `GET` | `/rooms/{id}/guests` | anyone | who's in the room, paged |
| `PATCH` | `/rooms/{id}/guests/{guestId}` | guest | change your own nickname |
| `DELETE` | `/rooms/{id}/guests/{guestId}` | host | kick a guest |
| `GET` | `/tracks/search?q=` | guest | search iTunes (cached for an hour) |
| `GET` | `/rooms/{id}/queue` | anyone | the ranked queue, paged |
| `POST` | `/rooms/{id}/queue` | guest | add a song by its iTunes id |
| `DELETE` | `/rooms/{id}/queue/{itemId}` | host, or the guest who added it | remove a song |
| `PUT` | `/rooms/{id}/queue/{itemId}/vote` | guest | vote `1`, `-1`, or `0` to clear |
| `POST` | `/rooms/{id}/next` | host | skip to the next song |
| `GET` | `/rooms/{id}/now-playing` | anyone | what's playing, or `null` |
| `GET` | `/rooms/{id}/history` | anyone | songs that already played, paged |
| `WS` | `/rooms/{id}/stream` | anyone | live updates |

**Who** is the token the request needs, sent as `Authorization: Bearer <token>`. A host token comes from signup or login and lasts 24 hours. A guest token comes from joining a room and lasts as long as the room does. Sending the wrong kind of token is a `401`; the right kind on something you don't own is a `403`.

**Paged** endpoints take `?limit=` (1 to 100, default 50) and `?offset=` (default 0). Out-of-range values are a `422`.

**Errors** always look the same: `{"detail": "what went wrong"}`. Validation failures are `422` and name the field.

### Example requests

Every request below is a `curl` you can paste. They walk through a party from start to finish, so run them in order. Start the server (either way from [Running Crowdsurf](#running-crowdsurf)), load the sample data, and set these in your shell:

```bash
API=http://localhost:8000/api/v1
HOST_TOKEN=<the host token seed.py printed>
GUEST_TOKEN=<maya's token from seed.py>
```

The seeded room is id `1` with join code `PARTY7`, and `seed.py` prints each guest's id next to their token. If you've rebuilt the demo party with `--reset`, the ids will be higher; swap in the ones it printed.

**Health**

```bash
curl http://localhost:8000/health
curl http://localhost:8000/health/ready
```

**Hosts: sign up, log in, who am I**

```bash
# a new host account (201). The email is lowercased; the password must be 8+ characters.
curl -X POST $API/auth/signup \
  -H "Content-Type: application/json" \
  -d '{"email": "bryan@example.com", "password": "correct-horse-battery"}'

# log in as the seeded host (200). Save access_token from the response as HOST_TOKEN.
curl -X POST $API/auth/login \
  -H "Content-Type: application/json" \
  -d '{"email": "dj@crowdsurf.app", "password": "demo-password-123"}'

# the logged-in host (200), or 401 without a token
curl $API/auth/me -H "Authorization: Bearer $HOST_TOKEN"
```

**Rooms**

```bash
# open a room (201). The seeded host already has one open, so this returns 409:
# a host can only have one open room at a time.
curl -X POST $API/rooms \
  -H "Authorization: Bearer $HOST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"mode": "vote"}'

# the host's open room (200)
curl $API/rooms/current -H "Authorization: Bearer $HOST_TOKEN"

# look up a room by join code, no token needed (200). 404 if no such code, 410 if it's closed.
curl $API/rooms/PARTY7

# lock the room so nobody new can join (200). Guests already inside keep full access.
curl -X PATCH $API/rooms/1 \
  -H "Authorization: Bearer $HOST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"is_locked": true}'

# and unlock it again
curl -X PATCH $API/rooms/1 \
  -H "Authorization: Bearer $HOST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"is_locked": false}'
```

**Guests**

```bash
# join the party with a nickname (201). Save the token from the response: it's shown only once.
curl -X POST $API/rooms/PARTY7/join \
  -H "Content-Type: application/json" \
  -d '{"nickname": "alex"}'

# who's here, in join order (200). Paged: this is the first two.
curl "$API/rooms/1/guests?limit=2&offset=0"

# change your own nickname (200). Use maya's id from seed.py. Another guest's id is a 403,
# a nickname someone else in the room already has is a 409.
curl -X PATCH $API/rooms/1/guests/1 \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"nickname": "maya b"}'

# the host kicks priya (204), using her id from seed.py. Her token stops working.
curl -X DELETE $API/rooms/1/guests/4 -H "Authorization: Bearer $HOST_TOKEN"
```

**Search** (needs a guest token and an internet connection, since it calls iTunes)

```bash
curl "$API/tracks/search?q=daft%20punk" -H "Authorization: Bearer $GUEST_TOKEN"
```

Each result has an `external_id`. That's what you send to add the song.

**Queue and votes**

```bash
# the ranked queue, highest score first (200). No token needed. Paged.
curl "$API/rooms/1/queue?limit=10&offset=0"

# add a song by its iTunes id (201): paste an external_id from the search results above.
# The server looks up the title, artist, and art itself. 409 if it's already queued or
# playing, 404 if iTunes has no song with that id.
curl -X POST $API/rooms/1/queue \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"external_id": "<external_id from search>"}'

# upvote a song (200): use an id from the queue response above. The reply has its new score.
curl -X PUT $API/rooms/1/queue/4/vote \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"value": 1}'

# change your mind: downvote it. One vote per guest per song, so this replaces the upvote.
curl -X PUT $API/rooms/1/queue/4/vote \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"value": -1}'

# take your vote back entirely
curl -X PUT $API/rooms/1/queue/4/vote \
  -H "Authorization: Bearer $GUEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"value": 0}'

# remove a song (204). The host can remove any song; a guest can remove only songs they added.
curl -X DELETE $API/rooms/1/queue/8 -H "Authorization: Bearer $HOST_TOKEN"   # an id from the queue
```

**Playback**

```bash
# what's playing right now (200), or null
curl $API/rooms/1/now-playing

# the host skips to the top of the queue (200). Returns the song that's now playing,
# or null if the queue was empty.
curl -X POST $API/rooms/1/next -H "Authorization: Bearer $HOST_TOKEN"

# songs that already played, most recent first (200). Paged.
curl "$API/rooms/1/history?limit=5&offset=0"
```

**Live updates**

The stream is a WebSocket, which `curl` can't open. The `websockets` package is already installed with the backend, so from `backend/` with the virtual environment active:

```bash
python -m websockets ws://localhost:8000/api/v1/rooms/1/stream
```

Leave it open, then add a song or vote from another terminal and the event appears:

```
{"type": "queue_updated"}     a song was added, removed, or voted on
{"type": "guests_updated"}    someone joined or was kicked
{"type": "now_playing"}       the host skipped to the next song
{"type": "room_closed"}       the host ended the party
```

The server only says *what* changed; the client re-fetches the queue or guest list it cares about. If the room doesn't exist the socket closes with code `4404`, if it's closed or expired `4410`, and if Redis goes away `1011` (reconnect).

**Closing the party**

```bash
# the host ends the party (204). Guest tokens stop working and the join code stops resolving (410).
curl -X DELETE $API/rooms/1 -H "Authorization: Bearer $HOST_TOKEN"

# confirm
curl -i $API/rooms/PARTY7
```

To start over, rebuild the demo party with `python seed.py --reset`.

**Things that should fail**

```bash
curl -i $API/auth/me                                               # 401: no token
curl -i $API/rooms/1/queue -X POST -H "Authorization: Bearer $HOST_TOKEN" \
  -H "Content-Type: application/json" -d '{"external_id": "1"}'   # 401: wrong kind of token
curl -i "$API/rooms/1/queue?limit=0"                                # 422: limit must be 1 to 100
curl -i $API/rooms/NOPE99                                           # 404: no such room
curl -i -X POST $API/auth/signup -H "Content-Type: application/json" \
  -d '{"email": "not-an-email", "password": "short"}'              # 422: names both problems
```

## Disclaimer

This repository is currently focused on the backend for our project requirements. We plan to eventually implement the front-end and make this a full stack application after this class is over.

## Team

- Bryan Pham
- Leila De Belen
- Justin Cox
- Roberto Chavez
