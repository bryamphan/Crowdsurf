# Project Roadmap

The following document covers what we're building, how to run it, who does what, the order we're building it in, and how we'll work together.

## 1. What are we building?

Crowdsurf is a party playlist where guests vote on what plays next. The host opens a room and shows a QR code. Guests scan it on their phones, add songs, and vote, and the queue reorders live on every screen.


The backend is the main part of our project, our frontend only needs to be good enough to demo it (we can always continue frontend after this class is over).

The [README](README.md) files has our stack, the design, the full list of API endpoints, and the data model. The endpoint list there is our **API contract**: the backend builds exactly those endpoints, and the frontend calls them.

## 2. How do I get it running?

### Install Docker

Docker runs Postgres, Redis, the backend, and the frontend for us, all set up and connected, so we don't have to install any of them ourselves.

On a Mac:

```bash
brew install --cask docker-desktop
open -a Docker
```

Accept the terms and wait for the whale icon in the menu bar to stop moving. On Windows, download Docker Desktop from docker.com. Check it worked:

```bash
docker --version
docker compose version
```

If you get `command not found`, make sure the Docker app is open, then open a new terminal tab.

### How do I run the app on my computer?

From the root of the repo:

```bash
cp .env.example .env
docker compose up --build
```

The first run takes a few minutes. When it's up, check:

- http://localhost:8000/health shows `{"status": "ok"}`
- http://localhost:8000/health/ready shows the database and Redis are reachable
- http://localhost:8000/docs lists every endpoint (Swagger). You'll use this page constantly to test the backend.
- http://localhost:5173 shows the frontend

Currently: Auth, rooms, queue, and playback work.

Stop everything with `Ctrl+C` or `docker compose down`. Your code edits reload automatically while it's running; no need to restart.

### Can I run the backend without Docker (optional)?

Faster for running tests, and gives your editor autocomplete. You still need the databases from Docker:

```bash
docker compose up db redis        # in one terminal

cd backend                        # in another
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements-dev.txt
uvicorn app.main:app --reload     # run the API
pytest                            # run the tests
```

In VS Code, pick `backend/.venv` as your Python interpreter (Command Palette, "Python: Select Interpreter") so imports stop showing as errors.

## 3. What's in our repository?

```
backend/
  app/
    main.py          start here: creates the app and registers every router
    routers/         the endpoints, one file per resource
    schemas/         Pydantic classes: the shape of requests and responses
    models/          SQLAlchemy classes: one per database table
    services/        the real logic (pub/sub, iTunes client, ...)
    core/            settings, database connection, Redis connection
  alembic/           database migrations
  tests/             pytest tests
frontend/
  src/
    main.jsx         start here: the routes (which page shows for which URL)
    api.js           helper for calling the backend; use it for every request
    pages/           Host, Join, Room
docker-compose.yml   runs everything together
.env.example         settings; copy to .env
.github/workflows/   CI: the checks that run on every push and PR
```

### What's the layered architecture of our backend?

Every feature touches the same layers:

```
request -> routers/ -> services/ -> models/ (Postgres) and Redis
           schemas/ validate the input and shape the output
```

- **Routers stay short.** Read the request, call a service, return a schema.
- **Services hold the logic.** That way it can be tested without going through HTTP.
- **Schemas and models are separate.** Changing a table shouldn't accidentally change what the API returns.

To use the database or Redis in an endpoint, take them as dependencies: `Depends(get_session)` from `app/core/db.py` and `Depends(get_redis)` from `app/core/redis.py`.

## 4. Role Delegation

| Area | Owner | Main files |
|---|---|---|
| Platform, auth, and playback | Bryan | `models/`, `alembic/versions/`, `core/security.py`, `routers/playback.py`, `tests/conftest.py` |
| Rooms, guests, and search | Leila | `routers/rooms.py` (Leila + Bryan), `routers/guests.py`, `routers/tracks.py`, `services/itunes.py`, `services/join_codes.py` |
| Queue and voting | Justin | `routers/queue.py` |
| Real-time and frontend | Bryan + Roberto | `services/pubsub.py`, the WebSocket in `routers/playback.py`, `frontend/src/` |
| Sample data, pagination, and API examples | Roberto | `seed.py`, `tests/test_seed.py`, pagination on list endpoints, curl examples in the README |

Files that don't exist yet (like `services/ranking.py`) are yours to create.

### Before You Push

Before every push, run these from /backend (with .venv active) and push only if they pass. Please make sure that you're tests pass (there's a green checkmark after you push).

The ruff commands are for formatting our code to make sure all of our code is consistent. For a project likes ours, Ruff is the most common choice for formatting.

- **Backend:** `ruff check .` (code quality), `ruff format --check .` (formatting), `alembic upgrade head` (migrations apply to a real Postgres), and `pytest`.
- **Frontend:** `npm ci` and `npm run build`.

If you get a red X, click it, open the failing step, and read the error at the bottom. To fix most backend failures, run these from `backend/`:

```bash
ruff check . --fix
ruff format .
pytest
```

### Writing Tests

All the setup lives in `backend/tests/conftest.py`. Don't import it; just name the fixture you want as a test argument and pytest hands it to you. Tests can be `async def` with no decorator.

### Adding a setting or a library

- **New setting:** add it to the `Settings` class in `backend/app/core/config.py` with a default, and to `.env.example` so everyone knows it exists. Never hardcode secrets or URLs.
- **New Python library:** add it to `backend/requirements.txt` (or `requirements-dev.txt` if it's only for tests) in the same PR that uses it.
- **New frontend library:** run `npm install <name>` in `frontend/`. Don't edit `package.json` by hand. Commit both `package.json` and `package-lock.json`.
