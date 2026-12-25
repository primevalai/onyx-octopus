use eventuali_core::{
    create_event_store, AggregateSnapshot, Event, EventData, EventStoreConfig, EventualiError,
    SnapshotCompression, SnapshotMetadata, SnapshotStore, SqliteSnapshotStore,
};
use sqlx::sqlite::{SqlitePool, SqlitePoolOptions};
use std::collections::HashMap;
use uuid::Uuid;

const INVALID_NAMES: [&str; 8] = [
    "",
    "1events",
    "my-events",
    "my events",
    "main.events",
    "événements",
    "events\"",
    "events (id TEXT); CREATE TABLE injected",
];

fn invalid_names() -> Vec<String> {
    let mut names: Vec<String> = INVALID_NAMES.iter().map(|name| name.to_string()).collect();
    names.push("a".repeat(64));
    names
}

fn valid_names() -> Vec<String> {
    vec![
        "tenant_events_2".to_string(),
        "_events".to_string(),
        "Events".to_string(),
        "a".repeat(63),
    ]
}

fn is_table_name_error(error: &Option<EventualiError>) -> bool {
    matches!(error, Some(EventualiError::Configuration(message)) if message.contains("Invalid table name"))
}

fn assert_table_name_error(error: EventualiError, name: &str) {
    let error = Some(error);
    assert!(is_table_name_error(&error), "{name:?} gave another error: {error:?}");
}

async fn single_connection_pool() -> SqlitePool {
    SqlitePoolOptions::new()
        .max_connections(1)
        .connect("sqlite://:memory:")
        .await
        .unwrap()
}

#[tokio::test]
async fn sqlite_store_rejects_invalid_table_names() {
    let mut wrong = Vec::new();
    for name in invalid_names() {
        let config = EventStoreConfig::sqlite_with_pool(":memory:".to_string(), 1)
            .with_table_name(name.clone());
        let error = create_event_store(config).await.err();
        if !is_table_name_error(&error) {
            wrong.push((name, error));
        }
    }

    assert!(wrong.is_empty(), "names without a table name error: {wrong:?}");
}

#[tokio::test]
async fn sqlite_store_rejects_invalid_name_from_deserialized_config() {
    let name = "events (id TEXT); CREATE TABLE injected";
    let config: EventStoreConfig = serde_json::from_value(serde_json::json!({
        "SQLite": { "database_path": ":memory:", "max_connections": 1, "table_name": name }
    }))
    .unwrap();

    match create_event_store(config).await {
        Ok(_) => panic!("{name:?} was accepted"),
        Err(error) => assert_table_name_error(error, name),
    }
}

// Port 1 has no server, so only a check before the connection gives this error.
#[tokio::test]
async fn postgres_store_rejects_invalid_table_names_before_it_connects() {
    for name in ["my-events", "events (id TEXT); CREATE TABLE injected"] {
        let config = EventStoreConfig::postgres("postgresql://127.0.0.1:1/none".to_string())
            .with_table_name(name.to_string());
        match tokio::time::timeout(std::time::Duration::from_secs(2), create_event_store(config)).await {
            Ok(Err(error)) => assert_table_name_error(error, name),
            Ok(Ok(_)) => panic!("{name:?} was accepted"),
            Err(_) => panic!("{name:?} was not rejected before the connection"),
        }
    }
}

#[tokio::test]
async fn snapshot_store_rejects_invalid_table_names() {
    let mut wrong = Vec::new();
    for name in invalid_names() {
        let pool = single_connection_pool().await;
        let error = SqliteSnapshotStore::new(pool, Some(name.clone())).err();
        if !is_table_name_error(&error) {
            wrong.push((name, error));
        }
    }

    assert!(wrong.is_empty(), "names without a table name error: {wrong:?}");
}

#[tokio::test]
async fn sqlite_store_uses_valid_custom_table_names() {
    for name in valid_names() {
        let config = EventStoreConfig::sqlite_with_pool(":memory:".to_string(), 1)
            .with_table_name(name);
        let store = create_event_store(config).await.unwrap();
        let id = Uuid::new_v4().to_string();
        let event = Event::new(
            id.clone(),
            "User".to_string(),
            "UserRegistered".to_string(),
            1,
            1,
            EventData::from_json(&serde_json::json!({ "name": "Ada" })).unwrap(),
        );
        store.save_events(vec![event]).await.unwrap();

        assert_eq!(store.load_events(&id, None).await.unwrap().len(), 1);
        assert_eq!(store.load_events(&id, Some(1)).await.unwrap().len(), 0);
        assert_eq!(store.load_events_by_type("User", None).await.unwrap().len(), 1);
        assert_eq!(store.load_events_by_type("User", Some(1)).await.unwrap().len(), 0);
        assert_eq!(store.get_aggregate_version(&id).await.unwrap(), Some(1));
    }
}

#[tokio::test]
async fn snapshot_store_uses_default_and_valid_custom_table_names() {
    let names = valid_names().into_iter().map(Some).chain([None]);
    for name in names {
        let store = SqliteSnapshotStore::new(single_connection_pool().await, name).unwrap();
        store.initialize().await.unwrap();
        let config = eventuali_core::SnapshotConfig {
            snapshot_frequency: 1,
            ..Default::default()
        };
        let aggregate_id = "user-1".to_string();
        let snapshot = AggregateSnapshot {
            snapshot_id: Uuid::new_v4(),
            aggregate_id: aggregate_id.clone(),
            aggregate_type: "User".to_string(),
            aggregate_version: 1,
            state_data: vec![1, 2, 3],
            compression: SnapshotCompression::None,
            metadata: SnapshotMetadata {
                original_size: 3,
                compressed_size: 3,
                event_count: 1,
                checksum: String::new(),
                custom: HashMap::new(),
            },
            created_at: chrono::Utc::now(),
        };
        let id = snapshot.snapshot_id;

        assert!(store.should_take_snapshot(&aggregate_id, 1, &config).await.unwrap());
        store.save_snapshot(snapshot).await.unwrap();
        assert!(!store.should_take_snapshot(&aggregate_id, 1, &config).await.unwrap());
        assert_eq!(store.load_snapshot(id).await.unwrap().unwrap().state_data, vec![1, 2, 3]);
        assert!(store.load_latest_snapshot(&aggregate_id).await.unwrap().is_some());
        assert_eq!(store.list_snapshots(&aggregate_id).await.unwrap().len(), 1);
        assert_eq!(store.cleanup_old_snapshots(&config).await.unwrap(), 0);
        store.delete_snapshot(id).await.unwrap();
        assert!(store.load_snapshot(id).await.unwrap().is_none());
    }
}
