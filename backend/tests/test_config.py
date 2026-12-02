"""The app must refuse to start without a strong JWT secret."""

import pytest
from pydantic import ValidationError

from app.core.config import Settings

STRONG_SECRET = "x" * 48


def test_missing_secret_is_rejected(monkeypatch):
    monkeypatch.delenv("JWT_SECRET", raising=False)
    with pytest.raises(ValidationError, match="jwt_secret"):
        Settings(_env_file=None)


def test_short_secret_is_rejected():
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(_env_file=None, jwt_secret="too-short")


def test_placeholder_secret_is_rejected():
    with pytest.raises(ValidationError, match="at least 32"):
        Settings(_env_file=None, jwt_secret="change-me-to-a-long-random-string-in-production")


def test_strong_secret_is_accepted():
    assert Settings(_env_file=None, jwt_secret=STRONG_SECRET).jwt_secret == STRONG_SECRET
