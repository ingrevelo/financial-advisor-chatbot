"""The auth service over HTTP: register, login, who am I, and the ways each can fail."""

import pytest

from auth_app.security import create_token
from conftest import PASSWORD, SECRET


def error_of(response):
    return response.json()["error"]


# ---- register ----------------------------------------------------------------


def test_register_creates_a_user_without_returning_the_password(client):
    response = client.post("/register", json={"username": "  Ana  ", "password": PASSWORD, "display_name": "Ana R."})

    assert response.status_code == 201
    body = response.json()
    assert body["username"] == "ana" and body["display_name"] == "Ana R." and body["id"]
    assert PASSWORD not in response.text and "password" not in body


def test_display_name_defaults_to_the_username(client):
    body = client.post("/register", json={"username": "ana", "password": PASSWORD}).json()

    assert body["display_name"] == "ana"


def test_a_username_can_only_be_taken_once_whatever_its_case(registered):
    response = registered.post("/register", json={"username": "ANA", "password": PASSWORD})

    assert response.status_code == 409 and error_of(response)["code"] == "username_taken"


@pytest.mark.parametrize(
    "body, field",
    [
        ({"username": "ab", "password": PASSWORD}, "username"),
        ({"username": "has space", "password": PASSWORD}, "username"),
        ({"username": "ana", "password": "short"}, "password"),
        ({"username": "ana"}, "password"),
    ],
)
def test_register_rejects_invalid_input_without_echoing_it(client, body, field):
    response = client.post("/register", json=body)

    assert response.status_code == 422 and error_of(response)["code"] == "invalid_request"
    assert error_of(response)["message"].startswith(f"{field}:")
    assert "short" not in response.text and "has space" not in response.text


def test_registration_can_be_switched_off(make_client):
    with make_client(allow_registration=False) as client:
        response = client.post("/register", json={"username": "ana", "password": PASSWORD})

    assert response.status_code == 403 and error_of(response)["code"] == "registration_disabled"


# ---- login -------------------------------------------------------------------


def test_login_returns_a_token_that_opens_me(registered):
    response = registered.post("/login", json={"username": "Ana", "password": PASSWORD})

    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer" and body["user"]["username"] == "ana"

    me = registered.get("/me", headers={"Authorization": f"Bearer {body['access_token']}"})
    assert me.status_code == 200 and me.json()["id"] == body["user"]["id"]


def test_a_wrong_password_and_an_unknown_user_get_the_same_answer(registered):
    wrong = registered.post("/login", json={"username": "ana", "password": "not the password"})
    unknown = registered.post("/login", json={"username": "nobody", "password": "not the password"})

    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()
    assert error_of(wrong)["code"] == "invalid_credentials"


def test_too_many_failures_lock_the_account_even_for_the_right_password(make_client):
    with make_client(max_failed_logins=3, lockout_minutes=15) as client:
        client.post("/register", json={"username": "ana", "password": PASSWORD})
        for _ in range(3):
            client.post("/login", json={"username": "ana", "password": "wrong password"})

        response = client.post("/login", json={"username": "ana", "password": PASSWORD})

    assert response.status_code == 429 and error_of(response)["code"] == "too_many_attempts"
    assert response.headers["Retry-After"] == str(15 * 60)


def test_a_successful_login_resets_the_failure_count(make_client):
    with make_client(max_failed_logins=3) as client:
        client.post("/register", json={"username": "ana", "password": PASSWORD})
        for _ in range(2):
            client.post("/login", json={"username": "ana", "password": "wrong password"})
        assert client.post("/login", json={"username": "ana", "password": PASSWORD}).status_code == 200
        for _ in range(2):
            client.post("/login", json={"username": "ana", "password": "wrong password"})

        assert client.post("/login", json={"username": "ana", "password": PASSWORD}).status_code == 200


# ---- me ----------------------------------------------------------------------


@pytest.mark.parametrize("header", [None, "Bearer garbage", "Basic abc", "Bearer "])
def test_me_needs_a_valid_bearer_token(registered, header):
    headers = {"Authorization": header} if header is not None else {}

    response = registered.get("/me", headers=headers)

    assert response.status_code == 401 and error_of(response)["code"] == "unauthorized"


def test_me_rejects_an_expired_token(registered):
    user_id = registered.post("/login", json={"username": "ana", "password": PASSWORD}).json()["user"]["id"]
    expired = create_token(user_id, "ana", SECRET, minutes=-1)

    assert registered.get("/me", headers={"Authorization": f"Bearer {expired}"}).status_code == 401


def test_me_rejects_a_valid_token_for_a_user_that_no_longer_exists(registered):
    ghost = create_token("no-such-user", "ghost", SECRET, minutes=5)

    assert registered.get("/me", headers={"Authorization": f"Bearer {ghost}"}).status_code == 401


# ---- startup and health --------------------------------------------------------


def test_a_seed_user_is_created_once_and_can_log_in(make_client):
    options = {"seed_username": "demo", "seed_password": PASSWORD}
    with make_client(**options) as client:
        assert client.post("/login", json={"username": "demo", "password": PASSWORD}).status_code == 200
    with make_client(**options) as client:  # a second start does not fail or duplicate it
        assert client.post("/login", json={"username": "demo", "password": PASSWORD}).status_code == 200


def test_health_reports_ok(client):
    assert client.get("/health").json() == {"status": "ok"}


def test_settings_refuse_a_short_or_missing_secret(make_settings):
    from pydantic import ValidationError

    from auth_app.settings import Settings

    with pytest.raises(ValidationError):
        make_settings(jwt_secret="too-short")
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url="sqlite://")


@pytest.mark.parametrize("secret", ["<random_string_of_32_or_more_characters>", "<another_random_string_that_is_long>", "changeme" * 5])
def test_settings_refuse_the_placeholder_from_the_example_file(make_settings, secret):
    from pydantic import ValidationError

    with pytest.raises(ValidationError, match="placeholder"):
        make_settings(jwt_secret=secret)


@pytest.mark.parametrize(
    "options",
    [
        {"seed_username": "ab", "seed_password": PASSWORD},
        {"seed_username": "demo", "seed_password": "short"},
        {"seed_username": "demo"},
        {"seed_password": PASSWORD},
    ],
)
def test_a_seed_account_must_follow_the_same_rules_as_a_registration(make_settings, options):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_settings(**options)
