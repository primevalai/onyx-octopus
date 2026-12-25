"""An append returns an error for an attribute that the store cannot keep."""

import pytest

from eventuali import Aggregate, Event, EventStore

RESERVED = "$serde_json::private::RawValue"


class Item(Aggregate):
    """An aggregate that accepts each event."""

    def apply_event(self, event):
        pass


def nested(depth):
    value = 1
    for _ in range(depth):
        value = [value]
    return value


def item_with(value):
    """An aggregate with a valid event and an event that holds the value."""
    item = Item(id="item-1")
    item.apply(Event(first=1))
    item.apply(Event(value=value))
    return item


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [
    "\ud800",
    {"\ud800": 1},
    2**64,
    2**64 + 1,
    -(2**63) - 1,
    [{"deep": 10**400}],
    float("nan"),
    float("inf"),
    float("-inf"),
    {RESERVED: "x"},
    {RESERVED: "[1]"},
    {RESERVED: 1},
    {"a": 1, RESERVED: "[1]"},
    nested(127),
    nested(128),
], ids=lambda value: ascii(value)[:30])
async def test_append_refuses_a_value_that_it_cannot_keep(value):
    store = await EventStore.create("sqlite://:memory:")
    item = item_with(value)

    with pytest.raises(ValueError):
        await store.save(item)

    assert item.has_uncommitted_events()
    assert await store.load_events("item-1") == []


@pytest.mark.asyncio
async def test_the_error_names_the_attribute():
    store = await EventStore.create("sqlite://:memory:")

    with pytest.raises(ValueError, match="'value'"):
        await store.save(item_with(float("nan")))


@pytest.mark.asyncio
@pytest.mark.parametrize("value", [
    2**64 - 1,
    -(2**63),
    [0, 1, True, None, "", {}, []],
    [1.1, -0.0, 1.0, 1e16, 1e300, 5e-324, 2.0**64],
    {"$name": RESERVED, "a$": "\U0001f600"},
    nested(126),
], ids=lambda value: ascii(value)[:30])
async def test_append_keeps_a_valid_value(value):
    store = await EventStore.create("sqlite://:memory:")

    await store.save(item_with(value))

    events = await store.load_events("item-1")
    assert events[1].to_dict()["value"] == value


@pytest.mark.asyncio
async def test_append_accepts_decimals_with_many_digits():
    """Reading can change the last digit, which is no reason for an error."""
    store = await EventStore.create("sqlite://:memory:")
    value = [i**0.5 * 10.0 ** (i % 600 - 300) for i in range(1, 2000)]

    await store.save(item_with(value))

    events = await store.load_events("item-1")
    assert events[1].to_dict()["value"] == pytest.approx(value, rel=1e-15, abs=0)
