"""Login against the auth service and the sign-up page (no server needed)."""

import importlib.util
import sys
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]


def _load_accounts():
    spec = importlib.util.spec_from_file_location("ui_accounts", ROOT / "ui" / "accounts.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules["ui_accounts"] = module
    spec.loader.exec_module(module)
    return module


accounts = _load_accounts()
AUTH_URL = "http://auth:8001"


def fake_post(status=200, json=None, error=None, calls=None):
    def post(url, **kwargs):
        if calls is not None:
            calls.append((url, kwargs))
        if error:
            raise error
        return httpx.Response(status, json=json, request=httpx.Request("POST", url))

    return post


LOGIN_OK = {"access_token": "t", "token_type": "bearer", "user": {"id": "u1", "username": "ana", "display_name": "Ana"}}


# ---- login -------------------------------------------------------------------


def test_a_good_login_returns_the_account_and_sends_the_credentials_as_json():
    calls = []

    account = accounts.login("Ana", "secret-pass", AUTH_URL, post=fake_post(json=LOGIN_OK, calls=calls))

    assert account == accounts.Account(id="u1", username="ana", display_name="Ana", token="t")
    url, kwargs = calls[0]
    assert url == f"{AUTH_URL}/login"
    assert kwargs["json"] == {"username": "Ana", "password": "secret-pass"}
    assert kwargs["timeout"] > 0


@pytest.mark.parametrize("status", [401, 429])
def test_wrong_credentials_and_lockouts_are_a_plain_no(status):
    body = {"error": {"code": "invalid_credentials", "message": "x"}}

    assert accounts.login("ana", "nope", AUTH_URL, post=fake_post(status, body)) is None


@pytest.mark.parametrize(
    "post",
    [
        fake_post(error=httpx.ConnectError("refused")),
        fake_post(error=httpx.ReadTimeout("slow")),
        fake_post(500, {"detail": "boom"}),
        fake_post(200, {"unexpected": "shape"}),
        fake_post(200, {"user": {"id": "u1", "username": "ana", "display_name": "Ana"}}),  # no token
    ],
)
def test_a_broken_auth_service_is_reported_instead_of_looking_like_a_bad_password(post):
    with pytest.raises(accounts.AuthUnavailable):
        accounts.login("ana", "secret-pass", AUTH_URL, post=post)


# ---- register ----------------------------------------------------------------------


def test_a_good_registration_has_no_error():
    calls = []

    error = accounts.register("ana", "secret-pass", "Ana", AUTH_URL, post=fake_post(201, {"id": "u1"}, calls=calls))

    assert error is None and calls[0][0] == f"{AUTH_URL}/register"
    assert calls[0][1]["json"] == {"username": "ana", "password": "secret-pass", "display_name": "Ana"}


def test_a_blank_display_name_is_not_sent():
    calls = []

    accounts.register("ana", "secret-pass", "  ", AUTH_URL, post=fake_post(201, {}, calls=calls))

    assert "display_name" not in calls[0][1]["json"]


@pytest.mark.parametrize(
    "status, body, expected",
    [
        (409, {"error": {"code": "username_taken", "message": "That username is already taken."}}, "already taken"),
        (422, {"error": {"code": "invalid_request", "message": "password: String should have at least 8 characters"}},
         "at least 8 characters"),
        (403, {"error": {"code": "registration_disabled", "message": "New accounts are not open on this server."}},
         "not open"),
    ],
)
def test_the_services_reason_is_shown_to_the_person_registering(status, body, expected):
    assert expected in accounts.register("ana", "x", "", AUTH_URL, post=fake_post(status, body))


def test_registration_survives_an_unreachable_service():
    message = accounts.register("ana", "secret-pass", "", AUTH_URL, post=fake_post(error=httpx.ConnectError("x")))

    assert "try again" in message.lower()


# ---- the sign-up page -------------------------------------------------------------------


def page(post):
    app = FastAPI()
    app.include_router(accounts.build_router(AUTH_URL, post=post))
    return TestClient(app)


def test_the_form_asks_for_username_name_and_password_and_links_back_to_login():
    html = page(fake_post()).get("/register").text

    for field in ('name="username"', 'name="display_name"', 'name="password"'):
        assert field in html
    assert 'type="password"' in html and 'href="/login"' in html
    assert 'autocomplete="new-password"' in html


def test_a_good_submission_goes_to_the_login_page():
    response = page(fake_post(201, {"id": "u1"})).post(
        "/register", data={"username": "ana", "password": "secret-pass", "display_name": ""}, follow_redirects=False
    )

    assert response.status_code == 303 and response.headers["location"].startswith("/login")


def test_a_refused_submission_shows_the_reason_and_keeps_what_was_typed_except_the_password():
    body = {"error": {"code": "username_taken", "message": "That username is already taken."}}

    response = page(fake_post(409, body)).post(
        "/register", data={"username": "ana", "password": "secret-pass", "display_name": "Ana"}
    )

    assert response.status_code == 400
    assert "already taken" in response.text and 'value="ana"' in response.text
    assert "secret-pass" not in response.text


def test_what_the_person_typed_is_escaped_in_the_page():
    body = {"error": {"code": "invalid_request", "message": "username: <script>alert(1)</script>"}}

    response = page(fake_post(422, body)).post(
        "/register", data={"username": '"><script>x</script>', "password": "secret-pass", "display_name": ""}
    )

    assert "<script>" not in response.text


# ---- the session secret -----------------------------------------------------------------


@pytest.mark.parametrize("secret", ["", "short", "<another_random_string>" * 2, "changeme" * 5])
def test_a_missing_short_or_placeholder_session_secret_stops_the_ui(secret):
    with pytest.raises(RuntimeError, match="CHAINLIT_AUTH_SECRET"):
        accounts.require_strong_secret(secret)


def test_a_random_session_secret_is_accepted():
    accounts.require_strong_secret("k3J" * 12)
