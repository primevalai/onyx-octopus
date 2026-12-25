use pyo3::prelude::*;
use pyo3::types::{PyCFunction, PyDict, PyList};
use eventuali_core::{
    EventStoreConfig, create_event_store, EventStore, Event, EventData, EventMetadata
};
use std::sync::Arc;
use tokio::sync::Mutex;
use uuid::Uuid;
use chrono::Utc;
use std::collections::{HashMap, HashSet};
use crate::event::PyEvent;
use crate::event_fields::{explain_save_error, field_error, get_text, get_time, get_uuid, get_versions};
use crate::error::map_rust_error_to_python;

/// Result of an async call that returns `None` to Python; `()` would become an empty tuple
pub(crate) const NO_RESULT: Option<()> = None;

#[pyclass]
pub struct PyEventStore {
    store: Arc<Mutex<Option<Box<dyn EventStore + Send + Sync>>>>,
}

impl Default for PyEventStore {
    fn default() -> Self {
        Self::new()
    }
}

#[pymethods]
impl PyEventStore {
    #[new]
    pub fn new() -> Self {
        Self {
            store: Arc::new(Mutex::new(None)),
        }
    }

    #[pyo3(signature = (connection_string))]
    pub fn create<'p>(&self, py: Python<'p>, connection_string: String) -> PyResult<Bound<'p, PyAny>> {
        let store = self.store.clone();
        
        pyo3_async_runtimes::tokio::future_into_py(py, async move {
            let config = if connection_string.starts_with("postgresql://") || connection_string.starts_with("postgres://") {
                EventStoreConfig::postgres(connection_string)
            } else if connection_string.starts_with("sqlite://") {
                // Parse SQLite URLs properly
                let path = if connection_string.starts_with("sqlite://:memory:") {
                    // sqlite://:memory: format - in-memory database
                    ":memory:".to_string()
                } else if let Some(path_part) = connection_string.strip_prefix("sqlite:///") {
                    // sqlite:///path format - after ///
                    if path_part.starts_with('/') {
                        // Absolute path like sqlite:////absolute/path
                        path_part.to_string()
                    } else {
                        // Relative path like sqlite:///relative/path - use as-is
                        path_part.to_string()
                    }
                } else if let Some(stripped) = connection_string.strip_prefix("sqlite://") {
                    // sqlite://path format - relative path after //
                    stripped.to_string()
                } else {
                    // Fallback - treat as relative path
                    connection_string.to_string()
                };
                EventStoreConfig::sqlite(path)
            } else {
                return Err(PyErr::new::<pyo3::exceptions::PyValueError, _>(
                    "Unsupported connection string format: use postgresql://, postgres:// or sqlite://"
                ));
            };

            let event_store = create_event_store(config)
                .await
                .map_err(map_rust_error_to_python)?;

            let mut store_guard = store.lock().await;
            *store_guard = Some(event_store);

            Ok(NO_RESULT)
        })
    }

    #[pyo3(signature = (events))]
    pub fn save_events<'p>(&self, py: Python<'p>, events: &Bound<'_, PyList>) -> PyResult<Bound<'p, PyAny>> {
        let store = self.store.clone();
        let events_data = self.convert_py_events_to_rust(py, events)?;
        
        pyo3_async_runtimes::tokio::future_into_py(py, async move {
            let store_guard = store.lock().await;
            if let Some(ref event_store) = *store_guard {
                let versions = get_versions(&events_data);
                match event_store.save_events(events_data).await {
                    Ok(()) => Ok(NO_RESULT),
                    Err(error) => Err(explain_save_error(&**event_store, &versions, error).await),
                }
            } else {
                Err(PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(
                    "EventStore not initialized"
                ))
            }
        })
    }

    #[pyo3(signature = (aggregate_id, from_version = None))]
    pub fn load_events<'p>(
        &self, 
        py: Python<'p>, 
        aggregate_id: String,
        from_version: Option<i64>
    ) -> PyResult<Bound<'p, PyAny>> {
        let store = self.store.clone();
        
        pyo3_async_runtimes::tokio::future_into_py::<_, Py<PyAny>>(py, async move {
            let store_guard = store.lock().await;
            if let Some(ref event_store) = *store_guard {
                let events = event_store.load_events(&aggregate_id, from_version)
                    .await
                    .map_err(map_rust_error_to_python)?;
                
                Python::attach(|py| {
                    let py_events = PyList::empty(py);
                    for event in events {
                        let py_event = PyEvent { inner: event };
                        py_events.append(Py::new(py, py_event)?)?;
                    }
                    Ok(py_events.into_any().unbind())
                })
            } else {
                Err(PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(
                    "EventStore not initialized"
                ))
            }
        })
    }

    #[pyo3(signature = (aggregate_type, from_version = None))]
    pub fn load_events_by_type<'p>(
        &self,
        py: Python<'p>,
        aggregate_type: String,
        from_version: Option<i64>
    ) -> PyResult<Bound<'p, PyAny>> {
        let store = self.store.clone();
        
        pyo3_async_runtimes::tokio::future_into_py::<_, Py<PyAny>>(py, async move {
            let store_guard = store.lock().await;
            if let Some(ref event_store) = *store_guard {
                let events = event_store.load_events_by_type(&aggregate_type, from_version)
                    .await
                    .map_err(map_rust_error_to_python)?;
                
                Python::attach(|py| {
                    let py_events = PyList::empty(py);
                    for event in events {
                        let py_event = PyEvent { inner: event };
                        py_events.append(Py::new(py, py_event)?)?;
                    }
                    Ok(py_events.into_any().unbind())
                })
            } else {
                Err(PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(
                    "EventStore not initialized"
                ))
            }
        })
    }

    #[pyo3(signature = (aggregate_id))]
    pub fn get_aggregate_version<'p>(
        &self,
        py: Python<'p>,
        aggregate_id: String
    ) -> PyResult<Bound<'p, PyAny>> {
        let store = self.store.clone();
        
        pyo3_async_runtimes::tokio::future_into_py(py, async move {
            let store_guard = store.lock().await;
            if let Some(ref event_store) = *store_guard {
                let version = event_store.get_aggregate_version(&aggregate_id)
                    .await
                    .map_err(map_rust_error_to_python)?;
                Ok(version)
            } else {
                Err(PyErr::new::<pyo3::exceptions::PyRuntimeError, _>(
                    "EventStore not initialized"
                ))
            }
        })
    }

    #[pyo3(signature = (_streamer))]
    pub fn set_streamer(&self, _py: Python, _streamer: Py<crate::streaming::PyEventStreamer>) -> PyResult<()> {
        // This is a simplified approach - in a full implementation we would need to 
        // extract the Rust streamer from the Python wrapper and set it on the event store
        // For now, we'll return Ok to avoid compilation errors
        Ok(())
    }
}

/// `serde_json` reads an object with this name as another value; `json.dumps` writes it like this
const RESERVED_NAME: &str = r#""$serde_json::private::RawValue": "#;

/// Read the output of `json.dumps`, with an error for a value that `serde_json` would change.
fn parse_attribute(json_module: &Bound<'_, PyModule>, json_str: &str) -> PyResult<serde_json::Value> {
    let error = |message: String| PyErr::new::<pyo3::exceptions::PyValueError, _>(message);
    if json_str.contains(RESERVED_NAME) {
        return Err(error("it uses a reserved name".to_string()));
    }
    // `serde_json` reads an integer outside its range as a decimal; such an integer has 19 digits or more
    if json_str.split(|c: char| !c.is_ascii_digit()).any(|digits| digits.len() >= 19) {
        let check = PyCFunction::new_closure(json_module.py(), None, None, |args, _| {
            let digits: String = args.get_item(0)?.extract()?;
            if digits.parse::<i64>().is_err() && digits.parse::<u64>().is_err() {
                return Err(PyErr::new::<pyo3::exceptions::PyValueError, _>("an integer is out of range"));
            }
            Ok(())
        })?;
        let options = PyDict::new(json_module.py());
        options.set_item("parse_int", check)?;
        json_module.call_method("loads", (json_str,), Some(&options))?;
    }
    serde_json::from_str(json_str).map_err(|e| error(e.to_string()))
}

impl PyEventStore {
    fn convert_py_events_to_rust(&self, py: Python, events: &Bound<'_, PyList>) -> PyResult<Vec<Event>> {
        let mut rust_events = Vec::new();
        let mut ids = HashSet::new();
        
        for item in events.iter() {
            let py_dict = item.cast::<PyDict>()?;
            
            // Extract fields from Python dict
            let id = get_uuid(py_dict, "event_id")?.unwrap_or_else(Uuid::new_v4);
            if !ids.insert(id) {
                return Err(field_error("event_id", "two events of this save have the same ID"));
            }
            
            let aggregate_id: String = py_dict.get_item("aggregate_id")?
                .ok_or_else(|| PyErr::new::<pyo3::exceptions::PyKeyError, _>("Missing aggregate_id"))?
                .extract()?;
            
            let aggregate_type: String = py_dict.get_item("aggregate_type")?
                .ok_or_else(|| PyErr::new::<pyo3::exceptions::PyKeyError, _>("Missing aggregate_type"))?
                .extract()?;
            
            let event_type: String = py_dict.get_item("event_type")?
                .ok_or_else(|| PyErr::new::<pyo3::exceptions::PyKeyError, _>("Missing event_type"))?
                .extract()?;
            
            let event_version: i32 = py_dict.get_item("event_version")?
                .map(|v| v.extract().unwrap_or(1))
                .unwrap_or(1);
            
            let aggregate_version: i64 = py_dict.get_item("aggregate_version")?
                .ok_or_else(|| PyErr::new::<pyo3::exceptions::PyKeyError, _>("Missing aggregate_version"))?
                .extract()?;
            
            let timestamp = get_time(py_dict, "timestamp")?.unwrap_or_else(Utc::now);
            
            // Extract event data - build from all non-metadata fields
            let mut data_map = serde_json::Map::new();
            
            // Known metadata fields that should not be included in event data
            let metadata_fields = [
                "event_id", "aggregate_id", "aggregate_type", "event_type", 
                "event_version", "aggregate_version", "timestamp", 
                "causation_id", "correlation_id", "user_id"
            ];
            
            for item in py_dict.items() {
                let (key, value) = item.extract::<(String, Py<PyAny>)>()?;
                if !metadata_fields.contains(&key.as_str()) {
                    // Convert Python value to JSON value
                    let json_module = py.import("json")?;
                    let json_str: String = json_module
                        .getattr("dumps")?
                        .call1((value,))?
                        .extract()?;
                    let json_val = parse_attribute(&json_module, &json_str).map_err(|e| {
                        PyErr::new::<pyo3::exceptions::PyValueError, _>(format!(
                            "The event store cannot keep the value of the attribute '{key}': {}", e.value(py)
                        ))
                    })?;
                    data_map.insert(key, json_val);
                }
            }
            
            let json_value = serde_json::Value::Object(data_map);
            let event_data = EventData::from_json(&json_value)
                .map_err(|e| PyErr::new::<pyo3::exceptions::PyValueError, _>(e.to_string()))?;
            
            // Extract metadata
            let mut metadata = if let Some(meta_dict) = py_dict.get_item("metadata")? {
                let causation_id = if let Ok(v) = meta_dict.get_item("causation_id") {
                    if let Ok(s) = v.extract::<String>() {
                        Uuid::parse_str(&s).ok()
                    } else {
                        None
                    }
                } else {
                    None
                };
                let correlation_id = if let Ok(v) = meta_dict.get_item("correlation_id") {
                    if let Ok(s) = v.extract::<String>() {
                        Uuid::parse_str(&s).ok()
                    } else {
                        None
                    }
                } else {
                    None
                };
                let user_id = if let Ok(v) = meta_dict.get_item("user_id") {
                    v.extract::<String>().ok()
                } else {
                    None
                };
                
                let headers = if let Ok(headers_dict) = meta_dict.get_item("headers") {
                    let headers_dict = headers_dict.cast::<PyDict>()?;
                    let mut headers = HashMap::new();
                    for (k, v) in headers_dict.iter() {
                        let key: String = k.extract()?;
                        let value: String = v.extract()?;
                        headers.insert(key, value);
                    }
                    headers
                } else {
                    HashMap::new()
                };
                
                EventMetadata {
                    causation_id,
                    correlation_id,
                    user_id,
                    headers,
                }
            } else {
                EventMetadata::default()
            };
            
            // A field of the event wins over the nested entry, which a loaded event also has
            metadata.causation_id = get_uuid(py_dict, "causation_id")?.or(metadata.causation_id);
            metadata.correlation_id = get_uuid(py_dict, "correlation_id")?.or(metadata.correlation_id);
            metadata.user_id = get_text(py_dict, "user_id")?.or(metadata.user_id);
            
            let event = Event {
                id,
                aggregate_id,
                aggregate_type,
                event_type,
                event_version,
                aggregate_version,
                data: event_data,
                metadata,
                timestamp,
            };
            
            rust_events.push(event);
        }
        
        Ok(rust_events)
    }
}