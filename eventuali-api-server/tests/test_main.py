"""Tests for the main FastAPI application."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from eventuali_api_server.main import create_app


@pytest.fixture
def client(config):
    """Create test client."""
    with TestClient(create_app()) as client:
        yield client


def test_root_endpoint(client):
    """Test the root endpoint."""
    response = client.get("/")
    assert response.status_code == 200
    
    data = response.json()
    assert "name" in data
    assert "version" in data
    assert "description" in data
    assert "endpoints" in data
    
    endpoints = data["endpoints"]
    assert "events" in endpoints
    assert "health" in endpoints
    assert "docs" in endpoints


def test_health_endpoint(client):
    """Test the health check endpoint."""
    response = client.get("/health/")
    assert response.status_code == 200
    
    data = response.json()
    assert data["status"] == "healthy"
    assert "timestamp" in data
    assert data["api_connected"] is True
    assert data["database_connected"] is True
    assert client.get("/health/database").json()["connected"] is True


def test_health_endpoint_reports_a_broken_database(client, config):
    """A database without the events table is unhealthy."""
    path = Path(config.data_dir) / "events.db"
    with closing(sqlite3.connect(path)) as database:
        database.execute("DROP TABLE events")
    
    data = client.get("/health/").json()
    
    assert data["status"] == "unhealthy"
    assert data["database_connected"] is False


def test_cors_headers(client):
    """Test CORS headers are present."""
    response = client.options("/", headers={"Origin": "http://localhost:3000"})
    assert "access-control-allow-origin" in response.headers


def test_openapi_schema(client):
    """Test OpenAPI schema is accessible."""
    response = client.get("/openapi.json")
    assert response.status_code == 200
    
    schema = response.json()
    assert "openapi" in schema
    assert "info" in schema
    assert "paths" in schema


def test_docs_endpoint(client):
    """Test Swagger UI documentation."""
    response = client.get("/docs")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]