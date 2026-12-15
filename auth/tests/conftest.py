"""Shared fixtures for the auth service tests. Run from the repo root: pytest auth/tests"""

import sys
from pathlib import Path

import pytest

# auth/ holds the auth_app package. The name is unique on purpose: api/ already has an "app".
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from auth_app.api import create_app  # noqa: E402
from auth_app.settings import Settings  # noqa: E402

SECRET = "test-secret-" + "x" * 32
PASSWORD = "correct horse battery"


@pytest.fixture
def make_settings(tmp_path):
    def build(**overrides):
        values = {"jwt_secret": SECRET, "database_url": f"sqlite:///{tmp_path / 'auth.db'}"}
        return Settings(_env_file=None, **{**values, **overrides})

    return build


@pytest.fixture
def make_client(make_settings):
    def build(**overrides):
        return TestClient(create_app(make_settings(**overrides)))

    return build


@pytest.fixture
def client(make_client):
    with make_client() as test_client:
        yield test_client


@pytest.fixture
def registered(client):
    """A client with the user "ana" already registered."""
    response = client.post("/register", json={"username": "ana", "password": PASSWORD, "display_name": "Ana"})
    assert response.status_code == 201
    return client
