"""Shared fixtures for the API server tests."""

import pytest

from eventuali_api_server.config import APIServerConfig, set_config
from eventuali_api_server.dependencies.database import db_manager


@pytest.fixture
def config(tmp_path, monkeypatch):
    """Use an empty event store in a temporary folder."""
    config = APIServerConfig(
        data_dir=str(tmp_path / "events"),
        cors_origins=["http://localhost:3000"],
        log_level="debug"
    )
    set_config(config)
    monkeypatch.setattr(db_manager, "config", config)
    monkeypatch.setattr(db_manager, "_store", None)
    return config
