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

## Disclaimer

This repository is currently focused on the backend for our project requirements. We plan to eventually implement the front-end and make this a full stack application after this class is over.

## Team

- Bryan Pham
- Leila De Belen
- Justin Cox
- Roberto Chavez
