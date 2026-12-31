from __future__ import annotations

import hashlib
import json

import pytest

from rcc_graph import cli
from rcc_graph.config import get_settings
from rcc_graph.services.auth import authenticator


@pytest.fixture(autouse=True)
def environment(settings, tmp_path, monkeypatch):
    """Commands read real environment variables. A developer's own .env must not leak into the test."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("RCC_OBJECT_STORE", settings.object_store)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def test_status_without_a_revision(capsys):
    assert cli.main(["status"]) == 0
    assert "Nothing is published yet" in capsys.readouterr().out


def test_failures_return_a_non_zero_exit_code(capsys):
    """Step Functions decides whether to retry from the exit code."""
    assert cli.main(["build", "--run-id", "r1"]) == 1
    record = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    assert record["level"] == "ERROR"
    assert record["correlation_id"] == "r1"
    assert "RCC_GOOGLE_SERVICE_ACCOUNT_JSON" in record["exception"]


def test_secrets_come_from_a_dotenv_file(tmp_path, capsys):
    assert cli.main(["new-api-key", "laptop", "--role", "admin"]) == 0
    lines = [line.strip() for line in capsys.readouterr().out.splitlines()]
    key, entry = lines[1], lines[3]
    assert key not in entry
    (tmp_path / ".env").write_text(f"RCC_API_KEYS=[{entry}]\nRCC_NEO4J_PASSWORD=from-dotenv\nRCC_NEO4J_URI=bolt://x\n")
    get_settings.cache_clear()
    settings = get_settings()
    assert settings.api_keys[0].sha256 == hashlib.sha256(key.encode()).hexdigest()
    assert authenticator(settings, admin=True)(key).id == "laptop"
    assert settings.neo4j.password.get_secret_value() == "from-dotenv"
    assert "from-dotenv" not in repr(settings), "secrets must not appear in logs or tracebacks"
