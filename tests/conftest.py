"""Shared test setup: every test uses its own temporary database, never the real data/opsmind.db."""

import pytest


@pytest.fixture(autouse=True)
def temp_database(tmp_path, monkeypatch):
    monkeypatch.setattr("app.store.DB_PATH", tmp_path / "test_opsmind.db")
    from app import main

    main._hits.clear()  # fresh rate-limit counters per test
