"""Tests for event routes, with a real event store."""

import asyncio
import json
from datetime import datetime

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
    with TestClient(create_app(), raise_server_exceptions=False) as client:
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


async def post_with_limit(kind, event):
    """Emit an event; a request that never ends fails the test."""
    transport = httpx.ASGITransport(app=create_app())
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test"
    ) as client:
        try:
            return await asyncio.wait_for(
                client.post(f"/events/emit/{kind}", json=event), timeout=30
            )
        except asyncio.TimeoutError:
            pytest.fail("the request did not end")


async def test_emit_reports_a_store_error(config, monkeypatch):
    """An error of the store that is not a version conflict gives a 500."""
    async def save(aggregate):
        raise RuntimeError("disk full")

    monkeypatch.setattr(await db_manager.get_store(), "save", save)

    response = await post_with_limit("agent", AGENT_EVENT)

    assert response.status_code == 500
    assert response.json() == {"detail": "disk full"}


async def test_emit_reports_the_first_of_two_store_errors(config, monkeypatch):
    """An error of the read after a failed save does not hide the first error."""
    async def save(aggregate):
        raise RuntimeError("disk full")

    async def load_events(aggregate_id, from_version=None):
        raise RuntimeError("load failed")

    store = await db_manager.get_store()
    monkeypatch.setattr(store, "save", save)
    monkeypatch.setattr(store, "load_events", load_events)

    response = await post_with_limit("agent", AGENT_EVENT)

    assert response.status_code == 500
    assert response.json() == {"detail": "disk full"}


async def test_emit_does_not_wait_without_a_limit(config, monkeypatch):
    """A request that cannot start to store its event gets a 503."""
    store = await db_manager.get_store()
    monkeypatch.setattr(db_manager.config, "database_timeout", 0.1)

    async with db_manager.write_lock:
        response = await post_with_limit("agent", AGENT_EVENT)

    assert response.status_code == 503
    assert response.json() == {"detail": "The event store is busy, try again"}
    assert await store.load_events(AGENT_EVENT["aggregate_id"]) == []
    assert (await post_with_limit("agent", AGENT_EVENT)).status_code == 200


async def test_emit_limits_the_wait_of_many_requests(config, monkeypatch):
    """Requests that wait together all get a 503 and store nothing later."""
    store = await db_manager.get_store()
    real_save = store.save
    started, release = asyncio.Event(), asyncio.Event()

    async def save(aggregate):
        started.set()
        await release.wait()
        await real_save(aggregate)

    monkeypatch.setattr(store, "save", save)
    monkeypatch.setattr(db_manager.config, "database_timeout", 0.1)

    first = asyncio.ensure_future(post_with_limit("agent", AGENT_EVENT))
    await asyncio.wait_for(started.wait(), timeout=30)
    others = await asyncio.gather(*(
        post_with_limit("agent", AGENT_EVENT) for _ in range(20)
    ))
    release.set()
    stored = [await first, await post_with_limit("agent", AGENT_EVENT)]

    assert [r.status_code for r in others] == [503] * 20
    assert [r.status_code for r in stored] == [200, 200]
    events = await store.load_events(AGENT_EVENT["aggregate_id"])
    assert [str(e.event_id) for e in events] == [r.json()["event_id"] for r in stored]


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
async def test_emit_accepts_an_event_that_is_stored_before_an_error(
    config, monkeypatch, other_writer
):
    """A lost answer of the store does not turn a stored event into an error."""
    store = await db_manager.get_store()
    real_save = store.save

    async def save(aggregate):
        await real_save(aggregate)
        if other_writer:
            await save_other_event(real_save)
        raise RuntimeError("connection lost")

    monkeypatch.setattr(store, "save", save)

    response = await post_with_limit("agent", AGENT_EVENT)

    assert response.status_code == 200, response.text
    events = await store.load_events(AGENT_EVENT["aggregate_id"])
    ids = [str(event.event_id) for event in events]
    assert ids.count(response.json()["event_id"]) == 1
    assert len(ids) == 1 + other_writer


@pytest.mark.parametrize("kind", ["agent", "workflow", "system"])
async def test_emit_stops_when_other_writers_always_win(config, monkeypatch, kind):
    """A request that loses each version gets a 503 after ten attempts."""
    store = await db_manager.get_store()
    real_save = store.save
    attempts = []

    async def save(aggregate):
        attempts.append(aggregate.version)
        if len(attempts) <= 20:
            await save_other_event(real_save)
        raise RuntimeError("version conflict")

    monkeypatch.setattr(store, "save", save)

    response = await post_with_limit(kind, AGENT_EVENT)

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


def nested(levels, kind):
    """Build a value with the given number of lists or objects."""
    value = 1
    for _ in range(levels):
        value = [value] if kind is list else {"k": value}
    return value


def post_raw(client, kind, event):
    """Emit an event with text that an HTTP client refuses to encode."""
    return client.post(
        f"/events/emit/{kind}",
        content=json.dumps(event),
        headers={"content-type": "application/json"},
    )


TIME = "timestamp must be in the years 1 to 9999 in UTC"
DEPTH = "attributes can have at most 64 nested levels"
INTEGER = "attributes can hold only integers from -2^63 to 2^64-1"
NUMBER = "attributes can hold only finite numbers"
UNICODE = "text must be valid Unicode"
NAME = "attribute names cannot start with $"


@pytest.mark.parametrize("kind", ["agent", "workflow", "system"])
@pytest.mark.parametrize("change, detail", [
    ({"timestamp": "9999-12-31T23:59:59-05:00"}, TIME),
    ({"timestamp": "0001-01-01T00:00:00+05:00"}, TIME),
    ({"attributes": {"v": nested(65, list)}}, DEPTH),
    ({"attributes": {"v": nested(65, dict)}}, DEPTH),
    ({"attributes": {"v": 2**64}}, INTEGER),
    ({"attributes": {"v": [-2**63 - 1]}}, INTEGER),
    ({"attributes": {"v": float("nan")}}, NUMBER),
    ({"attributes": {"v": float("inf")}}, NUMBER),
    ({"attributes": {"v": "\ud800"}}, UNICODE),
    ({"attributes": {"v": {"\ud800": 1}}}, UNICODE),
    ({"name": "\ud800"}, UNICODE),
    ({"aggregate_id": "\ud800"}, UNICODE),
    ({"causation_id": "\ud800"}, UNICODE),
    ({"correlation_id": "\ud800"}, UNICODE),
    ({"attributes": {"$name": 1}}, NAME),
    ({"attributes": {"v": {"$name": 1}}}, NAME),
    ({"attributes": {"v": [{"$name": 1}]}}, NAME),
    ({"attributes": {"v": {"a": 1, "$name": 1}}}, NAME),
])
def test_emit_refuses_other_input(client, kind, change, detail):
    """Input outside the limits gives a 422 and stores nothing."""
    response = post_raw(client, kind, {**AGENT_EVENT, **change})

    assert response.status_code == 422
    assert response.json() == {"detail": detail}
    assert client.get("/events/").json()["events"] == []


@pytest.mark.parametrize("value", [5, ["x"], True])
@pytest.mark.parametrize("kind, field", [
    ("agent", "agent_name"), ("workflow", "user_prompt")
])
def test_emit_refuses_a_name_or_prompt_that_is_not_text(client, kind, field, value):
    """The name of an agent and the prompt of a workflow are text."""
    response = post_raw(client, kind, {"name": "n", "attributes": {field: value}})

    assert response.status_code == 422
    assert response.json() == {"detail": f"{field} must be text"}
    assert client.get("/events/").json()["events"] == []


@pytest.mark.parametrize("kind, field", [
    ("agent", "agent_name"), ("workflow", "user_prompt")
])
def test_emit_accepts_an_empty_name_or_prompt(client, kind, field):
    """A null name or prompt is stored as it was sent."""
    emit(client, kind, {"name": "n", "attributes": {field: None}})

    [event] = client.get("/events/").json()["events"]
    assert event["attributes"] == {field: None}


@pytest.mark.parametrize("value", [
    nested(64, list),
    nested(64, dict),
    2**64 - 1,
    -2**63,
    1.7976931348623157e308,
    "\U0001f600",
    None,
    "$name",
    ["$name"],
    {"na$me": 1, "name$": "$"},
])
def test_emit_keeps_the_last_accepted_values(client, value):
    """A value at a limit is stored and read back without a change."""
    emit(client, "agent", {**AGENT_EVENT, "attributes": {"v": value}})

    [event] = client.get("/events/").json()["events"]
    assert event["attributes"] == {"v": value}


@pytest.mark.parametrize("timestamp", [
    "0001-01-01T00:00:00Z",
    "9999-12-31T23:59:59.999999Z",
    "0001-01-01T00:00:00-05:00",
])
def test_emit_keeps_the_first_and_last_time(client, timestamp):
    """A time at a limit is stored and read back as the same moment."""
    emit(client, "agent", {**AGENT_EVENT, "timestamp": timestamp})

    [event] = client.get("/events/").json()["events"]
    stored, sent = (
        datetime.fromisoformat(text.replace("Z", "+00:00"))
        for text in (event["timestamp"], timestamp)
    )
    assert stored == sent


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
