"""Testing that every error response looks the same: {"detail": "some text"}."""

import json

from app.core.errors import server_error


async def test_invalid_input_explains_the_problem_without_repeating_it(client):
    body = {"email": "dj@example.com", "password": "secret1"}
    resp = await client.post("/api/v1/auth/signup", json=body)
    assert resp.status_code == 422
    assert resp.json() == {"detail": "body.password: String should have at least 8 characters"}


async def test_not_found_has_the_same_format(client):
    resp = await client.get("/api/v1/rooms/ZZZZZZ")
    assert resp.status_code == 404
    assert resp.json() == {"detail": "No room with that code"}


async def test_server_error_is_json_and_hides_the_cause():
    resp = await server_error(None, RuntimeError("database password is hunter2"))
    assert resp.status_code == 500
    assert json.loads(resp.body) == {"detail": "Something went wrong on the server"}
