"""
Tests for the session check (API-20): the bearer token on /chat, /chat/sync and cancel.

    pytest api/tests/test_auth.py
"""

import asyncio
import time

import httpx
import jwt
import pytest

from app.pipeline import Done, Sources, Token
from app.router import _generations
from app.settings import Settings
from main import app

SECRET = "x" * 32


def token(sub="u1", secret=SECRET, exp_in=60, algorithm="HS256"):
    claims = {"sub": sub, "exp": int(time.time()) + exp_in}
    return jwt.encode(claims, secret, algorithm=algorithm)


def bearer(value):
    return {"Authorization": f"Bearer {value}"}


class Echo:
    async def stream_answer(self, question, history, filters=None):
        yield Sources(sources=())
        yield Token("Hi")
        yield Done(answer_type="grounded")


class Endless:
    def __init__(self):
        self.cancelled = 0

    async def stream_answer(self, question, history, filters=None):
        try:
            yield Sources(sources=())
            await asyncio.sleep(3600)
        except asyncio.CancelledError:
            self.cancelled += 1
            raise


@pytest.fixture
def auth_on(monkeypatch):
    settings = Settings(_env_file=None, database_url="postgresql://x", auth_required=True, auth_jwt_secret=SECRET)
    monkeypatch.setattr("app.auth.get_settings", lambda: settings)


def run(monkeypatch, pipeline, scenario):
    monkeypatch.setattr(app.state, "pipeline", pipeline, raising=False)

    async def main():
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://api") as client:
            async with asyncio.timeout(5):
                await scenario(client)

    asyncio.run(main())


def post(path, headers=None):
    async def scenario(client):
        scenario.response = await client.post(
            path, json={"question": "Revenue?", "session_id": "s1"}, headers=headers or {}
        )

    return scenario


@pytest.mark.parametrize("path", ["/chat", "/chat/sync"])
@pytest.mark.parametrize(
    "headers",
    [
        None,
        {"Authorization": "Token abc"},
        {"Authorization": "Bearer "},
        bearer("not-a-jwt"),
        bearer(token(secret="y" * 32)),
        bearer(token(algorithm="HS512")),
    ],
)
def test_a_missing_or_invalid_token_is_a_401(monkeypatch, auth_on, path, headers):
    scenario = post(path, headers)
    run(monkeypatch, Echo(), scenario)

    response = scenario.response
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"]["code"] == "unauthorized"


def test_the_scheme_is_case_insensitive(monkeypatch, auth_on):
    scenario = post("/chat/sync", {"Authorization": f"bearer {token()}"})
    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 200


@pytest.mark.parametrize("missing", ["exp", "sub"])
def test_a_token_without_exp_or_sub_is_refused(monkeypatch, auth_on, missing):
    claims = {"sub": "u1", "exp": int(time.time()) + 60}
    del claims[missing]
    scenario = post("/chat/sync", bearer(jwt.encode(claims, SECRET, algorithm="HS256")))
    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 401


def test_an_unsigned_token_is_refused(monkeypatch, auth_on):
    unsigned = jwt.encode({"sub": "u1", "exp": int(time.time()) + 60}, None, algorithm="none")
    scenario = post("/chat/sync", bearer(unsigned))
    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 401


def test_a_401_comes_before_the_pipeline_is_asked(monkeypatch, auth_on):
    asked = []

    class Spy:
        async def stream_answer(self, question, history, filters=None):
            asked.append(question)
            yield Done(answer_type="grounded")

    scenario = post("/chat/sync")
    run(monkeypatch, Spy(), scenario)

    assert scenario.response.status_code == 401 and asked == []


def test_an_expired_token_says_so(monkeypatch, auth_on):
    scenario = post("/chat", bearer(token(exp_in=-10)))
    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 401
    assert "expired" in scenario.response.json()["error"]["message"]


@pytest.mark.parametrize("path", ["/chat", "/chat/sync"])
def test_a_valid_token_gets_the_answer(monkeypatch, auth_on, path):
    scenario = post(path, bearer(token()))
    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 200


def test_auth_off_needs_no_token(monkeypatch):
    scenario = post("/chat/sync")
    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 200


def test_cancel_needs_a_token_and_only_stops_the_own_conversation(monkeypatch, auth_on):
    pipeline = Endless()

    async def scenario(client):
        ask = asyncio.create_task(
            client.post("/chat", json={"question": "q", "session_id": "s1"}, headers=bearer(token("u1")))
        )
        while not _generations:
            await asyncio.sleep(0.01)

        assert (await client.post("/sessions/s1/cancel")).status_code == 401

        other = await client.post("/sessions/s1/cancel", headers=bearer(token("u2")))
        assert other.status_code == 204
        await asyncio.sleep(0.05)
        assert pipeline.cancelled == 0 and _generations

        own = await client.post("/sessions/s1/cancel", headers=bearer(token("u1")))
        assert own.status_code == 204
        await ask
        assert pipeline.cancelled == 1 and not _generations

    run(monkeypatch, pipeline, scenario)


def test_health_stays_open(monkeypatch, auth_on):
    async def scenario(client):
        scenario.response = await client.get("/health")

    run(monkeypatch, Echo(), scenario)

    assert scenario.response.status_code == 200
