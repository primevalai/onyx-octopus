"""Tests for the calling conventions of the native module."""

import asyncio
import operator
import re

import pytest

from eventuali import _eventuali as native

OPTIONAL_ARGUMENTS = [
    ("AuditManager.log_audit_event", ["metadata"]),
    (
        "AuditManager.search_audit_entries",
        ["user_id", "event_types", "start_time", "end_time", "limit"],
    ),
    ("GdprManager.record_consent", ["ip_address", "user_agent"]),
    ("GdprManager.register_data_subject", ["email", "name"]),
    ("ObservabilityService.generate_flame_graph", ["start_time", "end_time"]),
    ("ObservabilityService.record_metric", ["labels"]),
    ("ObservabilityService.start_profiling", ["metadata"]),
    ("OperationTimer.__exit__", ["_exc_type", "_exc_val", "_exc_tb"]),
    ("RbacManager.authenticate", ["ip_address"]),
    ("RbacManager.check_access", ["context"]),
    ("RbacManager.get_audit_trail", ["limit"]),
    ("SecurityUtils.benchmark_encryption", ["iterations"]),
    ("SecurityUtils.generate_salt", ["length"]),
    ("TenantConfigurationManager.export_configurations", ["environment"]),
    ("TenantConfigurationManager.get_all_configurations", ["environment"]),
    ("TenantConfigurationManager.get_configuration", ["environment"]),
    ("TenantManager.create_tenant", ["config"]),
    ("TenantManager.list_tenants", ["status_filter"]),
    ("TenantMetricsCollector.export_metrics", ["time_range"]),
    ("TenantMetricsCollector.get_metric_timeseries", ["start", "end"]),
    ("TenantMetricsCollector.record_metric", ["labels"]),
    ("TraceContext.add_event", ["attributes"]),
]


@pytest.mark.parametrize(("path", "expected"), OPTIONAL_ARGUMENTS)
def test_trailing_arguments_are_optional(path, expected):
    function = operator.attrgetter(path)(native)

    assert re.findall(r"(\w+)=None", function.__text_signature__) == expected


def test_calls_without_optional_arguments():
    assert native.CorrelationId() is not None
    assert native.HealthHttpServer(native.HealthConfig()) is not None
    assert native.PyEventStreamer() is not None
    assert native.ResourceLimits() is not None
    assert native.TenantConfig() is not None
    assert native.TenantManager().list_tenants() == []
    assert native.RbacManager().get_audit_trail() == []


@pytest.mark.parametrize(
    ("enum_name", "first", "second"),
    [
        ("BottleneckType", "Cpu", "Memory"),
        ("HealthStatus", "Healthy", "Degraded"),
        ("LogLevel", "Error", "Warn"),
        ("ProfileType", "Cpu", "Memory"),
        ("RegressionSeverity", "Low", "Medium"),
    ],
)
def test_enums_compare_by_value(enum_name, first, second):
    enum = getattr(native, enum_name)

    assert getattr(enum, first) == getattr(enum, first)
    assert getattr(enum, first) != getattr(enum, second)
    assert getattr(enum, first) == 0
    assert getattr(enum, second) == 1
    with pytest.raises(TypeError):
        hash(getattr(enum, first))


def test_async_calls_without_a_result_return_none():
    event = {
        "id": "5f0c7a52-3f6c-4b57-9c5e-2d0b8a3f1a10",
        "aggregate_id": "a-1",
        "aggregate_type": "User",
        "event_type": "UserRegistered",
        "aggregate_version": 1,
        "data": {"name": "Ann"},
    }

    async def call_all():
        store = native.PyEventStore()
        streamer = native.PyEventStreamer()
        projection = native.PyProjection(lambda received: None)
        native_event = native.PyEvent.from_dict(event)
        await streamer.subscribe({"id": "s-1"})
        return {
            "create": await store.create("sqlite://:memory:"),
            "save_events": await store.save_events([event]),
            "publish_event": await streamer.publish_event(native_event, 1, 1),
            "unsubscribe": await streamer.unsubscribe("s-1"),
            "handle_event": await projection.handle_event(native_event),
            "set_last_processed_position": (
                await projection.set_last_processed_position(1)
            ),
            "reset": await projection.reset(),
        }

    results = asyncio.run(call_all())

    assert results == dict.fromkeys(results)


def test_generated_salt_is_a_list_of_integers():
    salt = native.SecurityUtils.generate_salt(16)

    assert isinstance(salt, list)
    assert len(salt) == 16


def test_snapshot_data_types():
    service = native.SnapshotService()
    service.initialize("sqlite://:memory:", native.SnapshotConfig())
    snapshot = service.create_snapshot("a-1", "User", 1, b"state", 1)

    assert isinstance(snapshot.state_data, bytes)
    assert service.decompress_snapshot_data(snapshot) == list(b"state")
