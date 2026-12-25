"""Tests for event routes, with a real event store."""

import asyncio
import json

import httpx
import pytest
import uvicorn
from eventuali import Aggregate
from eventuali.event import UserRegistered
from fastapi.testclient import TestClient

from eventuali_api_server.dependencies.database import db_manager
from eventuali_api_server.main import create_app
from eventuali_api_server.routes.events import AgentEvent, EventLog

AGENT_EVENT = {
    "name": "agent.started",
    "attributes": {"agent_name": "test-agent", "message": "started"},
    "aggregate_id": "test-agent-123",
    "correlation_id": "workflow-456",
}


@pytest.fixture
def client(config):
    """Create test client."""
    with TestClient(create_app()) as client:
        yield client


def emit(client, kind, event):
    """Emit an event and return the response body."""
    response = client.post(f"/events/emit/{kind}", json=event)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["success"] is True
    return body


def test_emit_agent_event(client):
    """An emitted agent event can be read back."""
    body = emit(client, "agent", {**AGENT_EVENT, "causation_id": "parent-1"})

    [event] = client.get("/events/").json()["events"]
    assert event["event_id"] == body["event_id"]
    assert event["event_type"] == "AgentEvent"
    assert event["event_name"] == "agent.started"
    assert event["aggregate_id"] == "test-agent-123"
    assert event["aggregate_type"] == "agent_aggregate"
    assert event["agent_name"] == "test-agent"
    assert event["workflow_id"] == "workflow-456"
    assert event["parent_agent_id"] == "parent-1"
    assert event["attributes"] == AGENT_EVENT["attributes"]


def test_emit_workflow_event(client):
    """An emitted workflow event can be read back."""
    body = emit(client, "workflow", {
        "name": "workflow.started",
        "attributes": {"user_prompt": "Create a test file"},
        "aggregate_id": "workflow-789",
    })

    [event] = client.get("/events/").json()["events"]
    assert event["event_id"] == body["event_id"]
    assert event["event_type"] == "WorkflowEvent"
    assert event["aggregate_type"] == "workflow_aggregate"
    assert event["workflow_id"] == "workflow-789"
    assert event["user_prompt"] == "Create a test file"


def test_emit_system_event(client):
    """An emitted system event can be read back."""
    body = emit(client, "system", {
        "name": "session.started",
        "attributes": {"session_type": "interactive"},
        "aggregate_id": "session-abc",
    })

    [event] = client.get("/events/").json()["events"]
    assert event["event_id"] == body["event_id"]
    assert event["event_type"] == "SystemEvent"
    assert event["aggregate_type"] == "system_aggregate"
    assert event["session_id"] == "session-abc"


def test_emit_reports_a_store_error(client, monkeypatch):
    """An error of the store that is not a version conflict gives a 500."""
    async def save(aggregate):
        raise RuntimeError("disk full")

    monkeypatch.setattr(db_manager._store, "save", save)

    response = client.post("/events/emit/agent", json=AGENT_EVENT)

    assert response.status_code == 500
    assert response.json() == {"detail": "disk full"}


async def save_other_event(save):
    """Store an event of another writer as the next version of the aggregate."""
    store = db_manager._store
    log = EventLog(
        id=AGENT_EVENT["aggregate_id"],
        version=await store.get_aggregate_version(AGENT_EVENT["aggregate_id"]) or 0,
        aggregate_type="agent_aggregate",
    )
    log.apply(AgentEvent("other", "other-agent", AGENT_EVENT["aggregate_id"]))
    await save(log)


@pytest.mark.parametrize("other_writer", [False, True])
def test_emit_accepts_an_event_that_is_stored_before_an_error(
    client, monkeypatch, other_writer
):
    """A lost answer of the store does not turn a stored event into an error."""
    real_save = db_manager._store.save

    async def save(aggregate):
        await real_save(aggregate)
        if other_writer:
            await save_other_event(real_save)
        raise RuntimeError("connection lost")

    monkeypatch.setattr(db_manager._store, "save", save)

    body = emit(client, "agent", AGENT_EVENT)

    events = client.get("/events/").json()["events"]
    assert [e["event_id"] for e in events].count(body["event_id"]) == 1
    assert len(events) == 1 + other_writer


@pytest.mark.parametrize("kind", ["agent", "workflow", "system"])
def test_emit_stops_when_other_writers_always_win(client, monkeypatch, kind):
    """A request that loses each version gets a 503 after ten attempts."""
    real_save = db_manager._store.save
    attempts = []

    async def save(aggregate):
        attempts.append(aggregate.version)
        if len(attempts) <= 20:
            await save_other_event(real_save)
        raise RuntimeError("version conflict")

    monkeypatch.setattr(db_manager._store, "save", save)

    response = client.post(f"/events/emit/{kind}", json=AGENT_EVENT)

    assert response.status_code == 503
    assert response.json() == {"detail": "Too many writers for this aggregate, try again"}
    assert len(attempts) == 10


@pytest.mark.parametrize("timestamp", [
    "2025-01-02T03:04:05Z",
    "2025-01-02T03:04:05",
    "2025-01-02T04:04:05+01:00",
])
def test_emit_keeps_the_given_timestamp(client, timestamp):
    """The store keeps the time that the client sends."""
    emit(client, "agent", {**AGENT_EVENT, "timestamp": timestamp})

    [event] = client.get("/events/").json()["events"]
    assert event["timestamp"].startswith("2025-01-02T03:04:05")


async def test_concurrent_events_of_one_aggregate_are_all_stored(config, monkeypatch):
    """Requests at the same time wait for each other: each needs one save."""
    store = await db_manager.get_store()
    real_save = store.save
    saves = []

    async def save(aggregate):
        saves.append(aggregate)
        await real_save(aggregate)

    monkeypatch.setattr(store, "save", save)
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        responses = await asyncio.gather(*(
            client.post("/events/emit/agent", json=AGENT_EVENT)
            for _ in range(20)
        ))

    assert [r.status_code for r in responses] == [200] * 20
    events = await store.load_events("test-agent-123")
    assert [e.aggregate_version for e in events] == list(range(1, 21))
    assert len(saves) == 20


def test_get_events(client):
    """Test getting events with pagination."""
    for name in ("first", "second", "third"):
        emit(client, "agent", {**AGENT_EVENT, "name": name})

    response = client.get("/events/?limit=1&offset=1")

    assert response.status_code == 200
    data = response.json()
    assert [event["event_name"] for event in data["events"]] == ["second"]
    assert data["limit"] == 1
    assert data["offset"] == 1


def test_get_events_with_filters(client):
    """Test getting events with filters."""
    emit(client, "agent", AGENT_EVENT)
    emit(client, "system", {"name": "session.started"})

    for query in ("event_type=SystemEvent", "aggregate_type=system_aggregate"):
        response = client.get(f"/events/?{query}")
        assert response.status_code == 200
        [event] = response.json()["events"]
        assert event["event_name"] == "session.started"


def test_get_agent_events(client):
    """Test getting events for specific agent."""
    body = emit(client, "agent", AGENT_EVENT)

    response = client.get("/events/agents/test-agent-123")

    assert response.status_code == 200
    [event] = response.json()["events"]
    assert event["event_id"] == body["event_id"]


def test_get_workflow_events(client):
    """Test getting events for specific workflow."""
    body = emit(client, "workflow", {
        "name": "workflow.started", "aggregate_id": "workflow-456"
    })

    response = client.get("/events/workflows/workflow-456")

    assert response.status_code == 200
    [event] = response.json()["events"]
    assert event["event_id"] == body["event_id"]


def test_get_workflow_agents(client):
    """Test getting agents for a workflow without events."""
    response = client.get("/events/workflows/workflow-456/agents")

    assert response.status_code == 200
    assert response.json() == {"agents": []}


def test_invalid_event_data(client):
    """Test posting invalid event data."""
    # Missing required 'name' field
    invalid_data = {
        "attributes": {"key": "value"}
    }
    
    response = client.post("/events/emit/agent", json=invalid_data)
    assert response.status_code == 422  # Validation error


async def read_stream_message(monkeypatch, events):
    """Read the first message of the stream from a running server."""
    monkeypatch.setattr(db_manager, "get_recent_events", events)
    server = uvicorn.Server(uvicorn.Config(create_app(), port=0))
    task = asyncio.create_task(server.serve())
    try:
        while not server.started:
            await asyncio.sleep(0.01)
        port = server.servers[0].sockets[0].getsockname()[1]
        url = f"http://127.0.0.1:{port}/events/stream"
        message = {}
        async with httpx.AsyncClient(timeout=10) as client:
            async with client.stream("GET", url) as response:
                assert response.status_code == 200
                async for line in response.aiter_lines():
                    if not line:
                        return message
                    field, _, value = line.partition(": ")
                    message[field] = value
    finally:
        server.should_exit = True
        await asyncio.wait_for(task, timeout=15)


async def test_event_stream_sends_json(config, monkeypatch):
    """The stream sends a stored event as JSON."""
    class Stored(Aggregate):
        def apply_user_registered(self, event):
            pass

        @classmethod
        def get_aggregate_type(cls):
            return "agent_aggregate"

    aggregate = Stored(id="user-1")
    aggregate.apply(UserRegistered(name="it's", email="a@example.com"))
    await (await db_manager.get_store()).save(aggregate)
    [event] = await db_manager.get_recent_events()

    async def events(**filters):
        return [event]

    message = await read_stream_message(monkeypatch, events)

    assert message["event"] == "event"
    assert message["data"] == json.dumps(event)


async def test_event_stream_sends_errors_as_json(config, monkeypatch):
    """The stream sends an error as JSON."""
    async def events(**filters):
        raise RuntimeError("no database")

    message = await read_stream_message(monkeypatch, events)

    assert message["event"] == "error"
    assert message["data"] == json.dumps({"error": "no database"})
