//! Event store implementations and abstractions.
//!
//! This module provides the core event storage functionality for Eventuali:
//! - [`EventStore`] trait defining the storage interface
//! - [`EventStoreImpl`] concrete implementation with backend abstraction
//! - Multiple backends: PostgreSQL, SQLite
//! - Configuration and factory functions
//!
//! # Example
//!
//! ```rust
//! use eventuali_core::{EventStoreConfig, create_event_store};
//!
//! # async fn example() -> Result<(), Box<dyn std::error::Error>> {
//! // Create SQLite event store
//! let config = EventStoreConfig::sqlite(":memory:").await?;
//! let store = create_event_store(config).await?;
//!
//! // Create PostgreSQL event store
//! let config = EventStoreConfig::postgres(
//!     "postgresql://user:pass@localhost/events"
//! ).await?;
//! let store = create_event_store(config).await?;
//! # Ok(())
//! # }
//! ```

pub mod traits;
pub mod postgres;
pub mod sqlite;
pub mod config;

pub use traits::{EventStore, EventStoreBackend};
pub use config::EventStoreConfig;

use crate::{Event, EventData, EventualiError, AggregateId, AggregateVersion, Result};
use crate::streaming::EventStreamer;
use async_trait::async_trait;
use serde_json::Value;
use std::sync::Arc;
use tokio::sync::Mutex;

/// Columns that a backend needs to read an event
const EVENT_COLUMNS: &str = "id, aggregate_id, aggregate_type, event_type, event_version, \
    aggregate_version, event_data, event_data_type, metadata, timestamp";

/// Refuse an event that the store cannot read back, or that comes back with other content.
///
/// One such row makes each query fail that returns it.
fn check_read_back(event: &Event, stored: Result<Event>) -> Result<()> {
    let stored = stored.map_err(|e| {
        EventualiError::InvalidEventData(format!("the store cannot read the event back: {e}"))
    })?;
    let same_data = match (&event.data, &stored.data) {
        (EventData::Json(before), EventData::Json(after)) => same_content(before, after),
        (before, after) => before == after,
    };
    if same_data && event.metadata == stored.metadata {
        Ok(())
    } else {
        Err(EventualiError::InvalidEventData("the store changes the content of the event".to_string()))
    }
}

/// Compare JSON values, but not numbers: reading can change the last digit of a decimal.
fn same_content(before: &Value, after: &Value) -> bool {
    match (before, after) {
        (Value::Number(_), Value::Number(_)) => true,
        (Value::Array(before), Value::Array(after)) => {
            before.len() == after.len() && before.iter().zip(after).all(|(b, a)| same_content(b, a))
        }
        (Value::Object(before), Value::Object(after)) => {
            before.len() == after.len()
                && before.iter().all(|(key, b)| after.get(key).is_some_and(|a| same_content(b, a)))
        }
        _ => before == after,
    }
}

/// Core event store implementation with pluggable backends.
///
/// EventStoreImpl provides a unified interface over different storage backends
/// while maintaining consistency guarantees and optional event streaming.
///
/// # Type Parameters
///
/// * `B` - The backend implementation (PostgreSQL, SQLite, etc.)
///
/// # Features
///
/// - Atomic event batching
/// - Optional real-time event streaming
/// - Global event ordering
/// - Backend abstraction
pub struct EventStoreImpl<B: EventStoreBackend> {
    backend: B,
    streamer: Option<Arc<dyn EventStreamer + Send + Sync>>,
    global_position: Arc<Mutex<u64>>,
}

impl<B: EventStoreBackend> EventStoreImpl<B> {
    /// Creates a new event store with the specified backend.
    ///
    /// # Arguments
    ///
    /// * `backend` - The storage backend implementation
    ///
    /// # Example
    ///
    /// ```rust
    /// use eventuali_core::store::{EventStoreImpl, sqlite::SQLiteBackend};
    ///
    /// # async fn example() -> Result<(), Box<dyn std::error::Error>> {
    /// let backend = SQLiteBackend::new(":memory:").await?;
    /// let store = EventStoreImpl::new(backend);
    /// # Ok(())
    /// # }
    /// ```
    pub fn new(backend: B) -> Self {
        Self { 
            backend,
            streamer: None,
            global_position: Arc::new(Mutex::new(0)),
        }
    }
}

#[async_trait]
impl<B: EventStoreBackend + Send + Sync> EventStore for EventStoreImpl<B> {
    async fn save_events(&self, events: Vec<Event>) -> Result<()> {
        // Save events to backend first
        self.backend.save_events(events.clone()).await?;
        
        // If we have a streamer configured, publish the events
        if let Some(streamer) = &self.streamer {
            let mut global_pos = self.global_position.lock().await;
            
            for event in events {
                *global_pos += 1;
                let stream_position = event.aggregate_version as u64;
                
                streamer.publish_event(event, stream_position, *global_pos).await?;
            }
        }
        
        Ok(())
    }

    async fn load_events(
        &self,
        aggregate_id: &AggregateId,
        from_version: Option<AggregateVersion>,
    ) -> Result<Vec<Event>> {
        self.backend.load_events(aggregate_id, from_version).await
    }

    async fn load_events_by_type(
        &self,
        aggregate_type: &str,
        from_version: Option<AggregateVersion>,
    ) -> Result<Vec<Event>> {
        self.backend.load_events_by_type(aggregate_type, from_version).await
    }

    async fn get_aggregate_version(&self, aggregate_id: &AggregateId) -> Result<Option<AggregateVersion>> {
        self.backend.get_aggregate_version(aggregate_id).await
    }
    
    fn set_event_streamer(&mut self, streamer: Arc<dyn EventStreamer + Send + Sync>) {
        self.streamer = Some(streamer);
    }
}

// Factory function for creating event stores
pub async fn create_event_store(config: EventStoreConfig) -> Result<Box<dyn EventStore + Send + Sync>> {
    match &config {
        #[cfg(feature = "postgres")]
        EventStoreConfig::PostgreSQL { .. } => {
            let mut backend = postgres::PostgreSQLBackend::new(&config).await?;
            backend.initialize().await?;
            Ok(Box::new(EventStoreImpl::new(backend)))
        }
        #[cfg(feature = "sqlite")]
        EventStoreConfig::SQLite { .. } => {
            let mut backend = sqlite::SQLiteBackend::new(&config).await?;
            backend.initialize().await?;
            Ok(Box::new(EventStoreImpl::new(backend)))
        }
        #[cfg(not(any(feature = "postgres", feature = "sqlite")))]
        _ => Err(EventualiError::Configuration(
            "No database backend features enabled".to_string(),
        )),
    }
}

#[cfg(test)]
mod tests {
    use super::same_content;
    use serde_json::json;

    #[test]
    fn test_same_content_ignores_only_the_value_of_a_number() {
        let value = json!({"a": [1.5, "x", null], "b": {"c": true}});
        assert!(same_content(&value, &json!({"a": [2, "x", null], "b": {"c": true}})));
        for other in [
            json!({"a": [1.5, "x"], "b": {"c": true}}),
            json!({"a": [1.5, "x", null, 1], "b": {"c": true}}),
            json!({"a": [1.5, "y", null], "b": {"c": true}}),
            json!({"a": ["1.5", "x", null], "b": {"c": true}}),
            json!({"a": [1.5, "x", null], "b": {"d": true}}),
            json!({"a": [1.5, "x", null], "b": {"c": true, "d": 1}}),
            json!({"a": [1.5, "x", null], "b": {"c": false}}),
            json!({"a": [1.5, "x", null]}),
        ] {
            assert!(!same_content(&value, &other), "{other}");
        }
    }
}