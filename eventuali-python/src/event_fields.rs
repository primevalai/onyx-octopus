//! Reads the ID, time and correlation fields of a Python event without a silent replacement.

use chrono::{DateTime, Datelike, Timelike, Utc};
use eventuali_core::{Event, EventStore, EventualiError};
use pyo3::exceptions::PyValueError;
use pyo3::prelude::*;
use pyo3::types::PyDict;
use uuid::Uuid;

use crate::error::map_rust_error_to_python;

pub(crate) fn field_error(name: &str, reason: &str) -> PyErr {
    PyValueError::new_err(format!("Cannot store the event field '{name}': {reason}"))
}

/// Get a field; a missing field and `None` are the same.
fn get_field<'py>(event: &Bound<'py, PyDict>, name: &str) -> PyResult<Option<Bound<'py, PyAny>>> {
    Ok(event.get_item(name)?.filter(|value| !value.is_none()))
}

pub(crate) fn get_text(event: &Bound<'_, PyDict>, name: &str) -> PyResult<Option<String>> {
    get_field(event, name)?
        .map(|value| value.extract().map_err(|_| field_error(name, "it must be valid text")))
        .transpose()
}

pub(crate) fn get_uuid(event: &Bound<'_, PyDict>, name: &str) -> PyResult<Option<Uuid>> {
    let Some(value) = get_field(event, name)? else {
        return Ok(None);
    };
    let uuid_class = value.py().import("uuid")?.getattr("UUID")?;
    let text = if value.is_instance(&uuid_class)? {
        value.str()?.extract()
    } else {
        value.extract::<String>()
    };
    text.ok()
        .and_then(|text| Uuid::parse_str(&text).ok())
        .map(Some)
        .ok_or_else(|| field_error(name, "it must be a UUID"))
}

/// Get a `datetime` or ISO 8601 text as UTC. A time without a zone is UTC.
pub(crate) fn get_time(event: &Bound<'_, PyDict>, name: &str) -> PyResult<Option<DateTime<Utc>>> {
    let Some(value) = get_field(event, name)? else {
        return Ok(None);
    };
    let range_error = || field_error(name, "it must be in the years 1 to 9999 in UTC");
    let datetime = value.py().import("datetime")?;
    let text = if !value.is_instance(&datetime.getattr("datetime")?)? {
        value.extract::<String>()
    } else if value.call_method0("utcoffset")?.is_none() {
        value.call_method0("isoformat")?.extract()
    } else {
        // chrono does not read an offset with seconds
        let utc = datetime.getattr("timezone")?.getattr("utc")?;
        let time = value.call_method1("astimezone", (utc,)).map_err(|_| range_error())?;
        time.call_method0("isoformat")?.extract()
    };
    let time = text
        .ok()
        .and_then(|text| {
            DateTime::parse_from_rfc3339(&text)
                .or_else(|_| DateTime::parse_from_rfc3339(&format!("{text}Z")))
                .ok()
        })
        // chrono reads second 60 and nanoseconds, but a Python datetime cannot hold them
        .filter(|time| time.nanosecond() < 1_000_000_000 && time.nanosecond() % 1_000 == 0)
        .ok_or_else(|| {
            field_error(name, "it must be a datetime, or ISO 8601 text that a datetime can hold")
        })?
        .with_timezone(&Utc);
    if !(1..=9999).contains(&time.year()) {
        return Err(range_error());
    }
    Ok(Some(time))
}

/// The aggregate and version of each event, to explain a failed save.
pub(crate) fn get_versions(events: &[Event]) -> Vec<(String, i64)> {
    events
        .iter()
        .map(|event| (event.aggregate_id.clone(), event.aggregate_version))
        .collect()
}

/// The store reports a repeated event ID as a version conflict; tell the two apart.
pub(crate) async fn explain_save_error(
    store: &(dyn EventStore + Send + Sync),
    versions: &[(String, i64)],
    error: EventualiError,
) -> PyErr {
    let EventualiError::OptimisticConcurrency { expected, .. } = error else {
        return map_rust_error_to_python(error);
    };
    let failed: Vec<_> = versions.iter().filter(|(_, version)| *version == expected).collect();
    for (index, event) in failed.iter().enumerate() {
        let stored = store.get_aggregate_version(&event.0).await;
        let is_free = matches!(stored, Ok(version) if version.unwrap_or(0) < expected);
        if !is_free || failed[..index].contains(event) {
            return map_rust_error_to_python(error);
        }
    }
    field_error(
        "event_id",
        &format!("another event has the ID of the event with version {expected}"),
    )
}
