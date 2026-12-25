"""The store keeps the ID, the time and the correlation fields of an event."""

import os
import time as time_module
from datetime import datetime, timedelta, timezone, tzinfo
from typing import List
from uuid import UUID, uuid4

import pytest

from eventuali import Aggregate, Event, EventStore
from eventuali._eventuali import PyEventStore

POSTGRES = "postgresql://eventuali:eventuali@127.0.0.1:5432/eventuali_test"
BACKENDS = ["sqlite://:memory:", POSTGRES]
NOON = datetime(2020, 2, 29, 12, 0, 0, 123456)


async def open_store(url):
    try:
        return await EventStore.create(url)
    except RuntimeError:
        if url == POSTGRES and "EVENTUALI_REQUIRE_POSTGRES" not in os.environ:
            pytest.skip("no PostgreSQL test server")
        raise


def new_log_class():
    """An aggregate class with its own aggregate type, for a shared database."""
    name = f"Log-{uuid4()}"

    class Log(Aggregate):
        events: List[Event] = []

        @classmethod
        def get_aggregate_type(cls):
            return name

        def apply_event(self, event):
            self.events.append(event)

        apply_json_event = apply_event
        apply_purchase = apply_event

    return Log


class JsonEvent(Event):
    """An event that writes its fields as text, like the events of the API server."""

    def model_dump(self, **kwargs):
        return super().model_dump(**{"mode": "json", **kwargs})


class Purchase(Event):
    user_id: str


class NoOffset(tzinfo):
    """A time zone without an offset, so Python sees the time as one without a zone."""

    def utcoffset(self, dt):
        return None


async def save_and_load(store, event):
    """Save the event, and return it from each of the three ways to load it."""
    log_class = new_log_class()
    log = log_class()
    log.apply(event)
    await store.save(log)
    return [
        (await store.load(log_class, log.id)).events[0],
        (await store.load_events(log.id))[0],
        (await store.load_events_by_type(log_class.get_aggregate_type()))[0],
    ]


def native_event(**fields):
    return {
        "aggregate_id": str(uuid4()),
        "aggregate_type": "Native",
        "event_type": "Event",
        "aggregate_version": 1,
        **fields,
    }


async def save_native(event):
    """Save a dictionary through the native store, and return the loaded dictionary."""
    store = PyEventStore()
    await store.create("sqlite://:memory:")
    await store.save_events([event])
    return (await store.load_events(event["aggregate_id"]))[0].to_dict()


@pytest.mark.asyncio
@pytest.mark.parametrize("event_class", [Event, JsonEvent])
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_the_fields_are_the_same_after_save_and_load(url, event_class):
    store = await open_store(url)
    fields = {
        "event_id": uuid4(),
        "timestamp": NOON.replace(tzinfo=timezone.utc),
        "causation_id": uuid4(),
        "correlation_id": uuid4(),
        "user_id": "user-1",
    }

    for event in await save_and_load(store, event_class(**fields)):
        assert {name: getattr(event, name) for name in fields} == fields


@pytest.mark.asyncio
@pytest.mark.parametrize("event_class", [Event, JsonEvent])
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_a_time_without_a_zone_is_utc(url, event_class):
    store = await open_store(url)

    for time in (
        NOON,
        NOON.replace(microsecond=0),
        NOON.replace(tzinfo=NoOffset()),
        datetime.min,
        datetime.max,
    ):
        for event in await save_and_load(store, event_class(timestamp=time)):
            assert event.timestamp == time.replace(tzinfo=timezone.utc)


@pytest.fixture
def local_time_zone(monkeypatch):
    """A local time that is not UTC."""
    if not hasattr(time_module, "tzset"):
        pytest.skip("this system cannot change the local time zone")
    monkeypatch.setenv("TZ", "XXX+7")
    time_module.tzset()
    yield
    monkeypatch.undo()
    time_module.tzset()


@pytest.mark.asyncio
@pytest.mark.parametrize("event_class", [Event, JsonEvent])
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_utcnow_is_kept_with_another_local_time_zone(url, event_class, local_time_zone):
    store = await open_store(url)
    assert datetime.now().astimezone().utcoffset() == timedelta(hours=-7)

    for event in (event_class(), event_class(timestamp=datetime.utcnow())):
        assert event.timestamp.tzinfo is None
        assert abs(event.timestamp.replace(tzinfo=timezone.utc) - datetime.now(timezone.utc)) < timedelta(minutes=1)
        for loaded in await save_and_load(store, event):
            assert loaded.timestamp == event.timestamp.replace(tzinfo=timezone.utc)


@pytest.mark.asyncio
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_a_time_with_an_offset_is_the_same_moment(url):
    store = await open_store(url)

    for offset in (timedelta(hours=-6), timedelta(hours=5, minutes=53, seconds=28)):
        time = NOON.replace(tzinfo=timezone(offset))
        for event in await save_and_load(store, Event(timestamp=time)):
            assert event.timestamp == time


@pytest.mark.asyncio
async def test_a_missing_id_or_time_gets_a_new_value():
    store = await EventStore.create("sqlite://:memory:")
    before = datetime.now(timezone.utc)

    events = await save_and_load(store, Event(event_id=None, timestamp=None))
    native = await save_native(native_event())

    after = datetime.now(timezone.utc)
    for event in events + [Event.from_dict(native)]:
        assert isinstance(event.event_id, UUID)
        assert before <= event.timestamp <= after
        assert event.causation_id is event.correlation_id is event.user_id is None


@pytest.mark.asyncio
@pytest.mark.parametrize("field, value", [
    ("event_id", "no-uuid"),
    ("event_id", 5),
    ("event_id", "\ud800"),
    ("causation_id", "no-uuid"),
    ("correlation_id", "order-5"),
    ("user_id", 5),
    ("user_id", "\ud800"),
    ("timestamp", "yesterday"),
    ("timestamp", "\ud800"),
    ("timestamp", 1.5),
    ("timestamp", NOON.date()),
    ("timestamp", "2020-02-29T12:00:00.123456789Z"),
    ("timestamp", "2016-12-31T23:59:60Z"),
    ("timestamp", "0000-06-01T00:00:00Z"),
    ("timestamp", "9999-12-31T23:59:59-01:00"),
    ("timestamp", datetime.max.replace(tzinfo=timezone(timedelta(hours=-1)))),
    ("timestamp", datetime.min.replace(tzinfo=timezone(timedelta(hours=1)))),
], ids=ascii)
async def test_a_value_that_cannot_be_kept_gives_an_error(field, value):
    store = await EventStore.create("sqlite://:memory:")
    log = new_log_class()()
    log.apply(Event())
    event = Event()
    setattr(event, field, value)
    log.apply(event)

    with pytest.raises(ValueError, match=f"'{field}'"):
        await store.save(log)

    assert len(log.get_uncommitted_events()) == 2
    assert await store.load_events(log.id) == []


@pytest.mark.asyncio
async def test_the_top_level_field_wins_over_the_nested_entry():
    store = await EventStore.create("sqlite://:memory:")
    old = {"user_id": "old", "causation_id": str(uuid4()), "correlation_id": str(uuid4())}
    loaded = (await save_and_load(store, Event(**old)))[1]
    fields = {
        "event_id": uuid4(),
        "user_id": "new",
        "causation_id": uuid4(),
        "correlation_id": uuid4(),
    }

    for event in await save_and_load(store, loaded.model_copy(update=fields)):
        assert {name: getattr(event, name) for name in fields} == fields


@pytest.mark.asyncio
async def test_the_nested_entry_still_works():
    nested = {
        "user_id": "user-1",
        "causation_id": str(uuid4()),
        "correlation_id": str(uuid4()),
        "headers": {"source": "test"},
    }

    loaded = await save_native(native_event(metadata=nested))

    assert loaded["metadata"] == nested
    assert loaded.get("user_id") == "user-1"
    assert loaded.get("causation_id") == nested["causation_id"]
    assert loaded.get("correlation_id") == nested["correlation_id"]


@pytest.mark.asyncio
async def test_a_class_with_a_required_user_id_loads_as_that_class():
    store = await EventStore.create("sqlite://:memory:")
    EventStore.register_event_class("Purchase", Purchase)
    try:
        for event in await save_and_load(store, Purchase(user_id="user-1")):
            assert type(event) is Purchase
            assert event.user_id == "user-1"
    finally:
        EventStore.unregister_event_class("Purchase")


@pytest.mark.asyncio
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_a_stored_event_id_is_refused_by_name(url):
    store = await open_store(url)
    log_class = new_log_class()
    event = Event()
    log = log_class()
    log.apply(event)
    await store.save(log)

    log.apply(event.model_copy())
    with pytest.raises(ValueError, match="'event_id'"):
        await store.save(log)
    assert log.has_uncommitted_events()

    other = log_class()
    other.apply(event.model_copy())
    with pytest.raises(ValueError, match="'event_id'"):
        await store.save(other)

    twice = log_class()
    new_event = Event()
    twice.apply(new_event)
    twice.apply(new_event)
    with pytest.raises(ValueError, match="'event_id'"):
        await store.save(twice)

    assert len(await store.load_events_by_type(log_class.get_aggregate_type())) == 1


@pytest.mark.asyncio
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_a_version_conflict_is_not_an_id_error(url):
    store = await open_store(url)
    log_class = new_log_class()
    log = log_class()
    log.apply(Event())
    await store.save(log)

    late = log_class(id=log.id)
    late.apply(Event())
    with pytest.raises(RuntimeError, match="concurrency"):
        await store.save(late)

    same_version = native_event()
    with pytest.raises(RuntimeError, match="concurrency"):
        await store._inner.save_events([same_version, dict(same_version)])


@pytest.mark.asyncio
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
@pytest.mark.parametrize("case", ["other aggregate", "same batch", "version conflict"])
async def test_a_refused_save_stores_nothing_and_keeps_the_events(url, case):
    store = await open_store(url)
    log_class = new_log_class()
    stored_event = Event()
    stored_log = log_class()
    stored_log.apply(stored_event)
    await store.save(stored_log)

    log = log_class(id=stored_log.id) if case == "version conflict" else log_class()
    new_event = Event()
    # A new event is first in the batch, except in the version conflict
    last_event = {
        "other aggregate": stored_event.model_copy(),
        "same batch": new_event,
        "version conflict": Event(),
    }[case]
    if case == "version conflict":
        error, text = RuntimeError, "concurrency"
    else:
        error, text = ValueError, "'event_id'"
    log.apply(new_event)
    log.apply(last_event)

    with pytest.raises(error, match=text):
        await store.save(log)

    events = await store.load_events_by_type(log_class.get_aggregate_type())
    assert [str(event.event_id) for event in events] == [str(stored_event.event_id)]
    assert len(log.get_uncommitted_events()) == 2


@pytest.mark.asyncio
@pytest.mark.parametrize("url", BACKENDS, ids=["sqlite", "postgresql"])
async def test_events_of_a_type_have_the_order_of_their_own_times(url):
    store = await open_store(url)
    log_class = new_log_class()
    for day in (2, 3, 1):
        log = log_class()
        log.apply(Event(timestamp=datetime(2020, 1, day)))
        await store.save(log)

    events = await store.load_events_by_type(log_class.get_aggregate_type())

    assert [event.timestamp.day for event in events] == [1, 2, 3]
