"""
Tests for the API configuration (api/app/settings.py).

    pip install -r api/requirements.txt pytest
    pytest api/tests
"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from app.settings import ENV_FILE, Settings

ROOT = Path(__file__).resolve().parents[2]

DB_URL = "postgresql://user:pass@db:5432/app"


@pytest.fixture
def env(monkeypatch):
    """Clean environment with only the required variables set; ignores any local .env."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    monkeypatch.setenv("DATABASE_URL", DB_URL)
    return monkeypatch


def load() -> Settings:
    return Settings(_env_file=None)


def test_defaults_when_only_required_vars_are_set(env):
    s = load()
    assert s.database_url == DB_URL
    assert s.pipeline_mode == "mock"
    assert s.max_question_chars == 4000
    assert s.max_output_tokens == 1000
    assert s.request_timeout_s == 60
    assert s.history_turns == 5
    assert s.top_k == 5
    assert s.rrf_k == 20
    assert s.table_boost_enabled is False


def test_missing_required_var_names_it(env):
    env.delenv("DATABASE_URL")
    with pytest.raises(ValidationError) as exc:
        load()
    assert "database_url" in str(exc.value)
    assert "Field required" in str(exc.value)


@pytest.mark.parametrize(
    "name, value",
    [
        ("MAX_QUESTION_CHARS", "a lot"),
        ("HISTORY_TURNS", "-1"),
        ("REQUEST_TIMEOUT_S", "-5"),
        ("TOP_K", "0"),
        ("RRF_K", "0"),
        ("PIPELINE_MODE", "pinecone"),
    ],
)
def test_invalid_value_is_rejected_and_named(env, name, value):
    env.setenv(name, value)
    with pytest.raises(ValidationError) as exc:
        load()
    assert name.lower() in str(exc.value)


def test_values_come_from_env(env):
    env.setenv("PIPELINE_MODE", "real")
    env.setenv("OPENAI_API_KEY", "sk-test")
    env.setenv("MAX_OUTPUT_TOKENS", "250")
    env.setenv("TOP_K", "8")
    env.setenv("RRF_K", "40")
    env.setenv("TABLE_BOOST_ENABLED", "true")
    s = load()
    assert s.pipeline_mode == "real"
    assert s.max_output_tokens == 250
    assert s.top_k == 8
    assert s.rrf_k == 40
    assert s.table_boost_enabled is True


def test_pinecone_vars_are_gone(env):
    env.setenv("PINECONE_API_KEY", "x")
    s = load()
    assert not any("pinecone" in name for name in s.model_dump())


def test_zero_history_turns_is_allowed(env):
    env.setenv("HISTORY_TURNS", "0")
    assert load().history_turns == 0


def test_real_mode_requires_openai_key(env):
    env.setenv("PIPELINE_MODE", "real")
    with pytest.raises(ValidationError) as exc:
        load()
    assert "OPENAI_API_KEY" in str(exc.value)
    env.setenv("OPENAI_API_KEY", "sk-test")
    assert load().pipeline_mode == "real"


def test_env_file_is_the_repo_root_dotenv():
    assert ENV_FILE == ROOT / ".env"


def test_auth_required_needs_the_jwt_secret(env):
    env.setenv("AUTH_REQUIRED", "true")
    with pytest.raises(ValidationError, match="AUTH_JWT_SECRET"):
        load()

    env.setenv("AUTH_JWT_SECRET", "x" * 32)
    assert load().auth_required is True


def test_auth_is_off_by_default(env):
    assert load().auth_required is False
