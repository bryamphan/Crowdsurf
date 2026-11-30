"""Smoke tests: the app starts and every planned endpoint exists.

test_api_contract_is_registered fails if someone deletes or renames an endpoint by
accident. If the team agrees to change an endpoint, update the list below in the
same PR.
"""


async def test_health(client):
    resp = await client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


async def test_api_contract_is_registered(client):
    """Every endpoint in the README should exist, even if it's still a stub."""
    paths = (await client.get("/openapi.json")).json()["paths"]
    expected = {
        "/api/v1/auth/signup": {"post"},
        "/api/v1/auth/login": {"post"},
        "/api/v1/auth/me": {"get"},
        "/api/v1/rooms": {"post"},
        "/api/v1/rooms/current": {"get"},
        "/api/v1/rooms/{code}": {"get"},
        "/api/v1/rooms/{room_id}": {"patch", "delete"},
        "/api/v1/rooms/{code}/join": {"post"},
        "/api/v1/rooms/{room_id}/guests": {"get"},
        "/api/v1/rooms/{room_id}/guests/{guest_id}": {"delete"},
        "/api/v1/tracks/search": {"get"},
        "/api/v1/rooms/{room_id}/queue": {"get", "post"},
        "/api/v1/rooms/{room_id}/queue/{item_id}": {"delete"},
        "/api/v1/rooms/{room_id}/queue/{item_id}/vote": {"put"},
        "/api/v1/rooms/{room_id}/next": {"post"},
        "/api/v1/rooms/{room_id}/now-playing": {"get"},
        "/api/v1/rooms/{room_id}/history": {"get"},
    }
    for path, methods in expected.items():
        assert path in paths, f"missing {path}"
        assert methods <= set(paths[path]), f"{path} missing {methods - set(paths[path])}"
