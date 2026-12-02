"""Enforce offline tests without Supabase credentials or private .env reads."""

import socket
from pathlib import Path

import pytest

from scraper import config
from scraper import live_search


@pytest.fixture(autouse=True)
def offline_without_real_credentials(monkeypatch):
    import local_search_api as api
    monkeypatch.setattr(api, 'embed_query', lambda query: [1.0, 0.0])
    monkeypatch.delenv('SHOPPIE_REQUIRE_SBERT', raising=False)
    for name in ("SUPABASE_URL", "SUPABASE_SECRET_KEY", "SUPABASE_PUBLISHABLE_KEY",
                 "SUPABASE_KEY", "SUPABASE_ANON_KEY", "SUPABASE_SERVICE_ROLE_KEY"):
        monkeypatch.delenv(name, raising=False)

    def blocked_network(*args, **kwargs):
        raise AssertionError("Offline tests must not open network connections.")

    monkeypatch.setattr(socket.socket, "connect", blocked_network)
    monkeypatch.setattr(socket, "create_connection", blocked_network)

    real_dotenv = Path(__file__).resolve().parents[1] / ".env"
    parse_dotenv = config.dotenv_values

    def temporary_dotenv_only(path, *args, **kwargs):
        if Path(path).resolve() == real_dotenv:
            raise AssertionError("Tests must use temporary configuration, not scraper/.env.")
        return parse_dotenv(path, *args, **kwargs)

    monkeypatch.setattr(config, "dotenv_values", temporary_dotenv_only)


@pytest.fixture(autouse=True)
def walmart_search_is_mocked(monkeypatch):
    monkeypatch.setattr(
        live_search,
        "discover_walmart_products",
        lambda *args, **kwargs: [],
    )
