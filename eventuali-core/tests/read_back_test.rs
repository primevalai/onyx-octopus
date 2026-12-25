//! An append never stores an event that the store cannot read back.

use chrono::{DateTime, TimeZone, Utc};
use eventuali_core::{
    create_event_store, Event, EventData, EventMetadata, EventStore, EventStoreConfig, EventualiError,
};
use serde_json::{json, Value};
use uuid::Uuid;

const POSTGRES_ADDRESS: &str = "localhost:5432";
const POSTGRES_URL: &str = "postgresql://eventuali:eventuali@localhost:5432/eventuali_test";

/// A name that `serde_json` uses itself when it reads an object
const RESERVED: &str = "$serde_json::private::RawValue";

type Store = Box<dyn EventStore + Send + Sync>;

async fn sqlite() -> Store {
    create_event_store(EventStoreConfig::sqlite(":memory:".to_string())).await.unwrap()
}

/// Skipped only if no server accepts a connection, as in `postgres_test.rs`.
async fn postgres() -> Option<Store> {
    if let Err(error) = tokio::net::TcpStream::connect(POSTGRES_ADDRESS).await {
        assert!(
            std::env::var_os("EVENTUALI_REQUIRE_POSTGRES").is_none(),
            "PostgreSQL is required but not available: {error}"
        );
        println!("PostgreSQL not available, skipping PostgreSQL tests");
        return None;
    }
    let config = EventStoreConfig::postgres(POSTGRES_URL.to_string());
    Some(create_event_store(config).await.unwrap())
}

fn event(aggregate_id: &str, version: i64, data: EventData) -> Event {
    Event::new(
        aggregate_id.to_string(),
        format!("type-{aggregate_id}"),
        "Tested".to_string(),
        1,
        version,
        data,
    )
}

fn nested(depth: usize) -> Value {
    (0..depth).fold(json!(1), |value, _| json!([value]))
}

/// Append a valid event and `bad` in one batch: nothing of it may stay in the store.
async fn assert_refused(store: &Store, name: &str, change: impl FnOnce(&mut Event)) {
    let aggregate_id = Uuid::new_v4().to_string();
    let good = event(&aggregate_id, 1, EventData::Json(json!({"a": 1})));
    let mut bad = event(&aggregate_id, 2, EventData::Json(json!({"a": 2})));
    change(&mut bad);

    let result = store.save_events(vec![good.clone(), bad]).await;

    assert!(
        matches!(result, Err(EventualiError::InvalidEventData(_))),
        "{name}: unexpected result {result:?}"
    );
    assert_eq!(store.get_aggregate_version(&aggregate_id).await.unwrap(), None, "{name}");
    store.save_events(vec![good]).await.unwrap();
    let loaded = store.load_events_by_type(&format!("type-{aggregate_id}"), None).await.unwrap();
    assert_eq!(loaded.len(), 1, "{name}");
}

async fn assert_refuses_unreadable_data(store: &Store) {
    let long_name = "z".repeat(40);
    let cases = [
        ("unreadable", json!({"v": {RESERVED: "x", long_name.as_str(): 1}})),
        ("reserved name alone", json!({"v": {RESERVED: "x"}})),
        ("other value", json!({"v": {RESERVED: "[1]"}})),
        ("other value in a list", json!({"v": [{RESERVED: "[1]"}]})),
        ("other value at the top", json!({RESERVED: "[1]"})),
        ("too deep", json!({"v": nested(127)})),
    ];
    for (name, data) in cases {
        assert_refused(store, name, |event| event.data = EventData::Json(data)).await;
    }
}

async fn assert_keeps_valid_data(store: &Store) {
    let values = [
        json!({"v": nested(126)}),
        json!({"v": RESERVED, "$name": {"a$": null}, "": ""}),
        json!({"v": [u64::MAX, i64::MIN, 0, true, "\u{1F600}\n\"\\"]}),
        json!("text"),
    ];
    for value in values {
        let aggregate_id = Uuid::new_v4().to_string();
        store.save_events(vec![event(&aggregate_id, 1, EventData::Json(value.clone()))]).await.unwrap();
        let loaded = store.load_events(&aggregate_id, None).await.unwrap();
        assert_eq!(loaded[0].data, EventData::Json(value));
    }

    // Reading can change the last digit of a decimal; that is no reason to refuse it
    let decimals: Vec<f64> = (1..2000u32)
        .map(|i| f64::from(i).sqrt() * 10f64.powi(i as i32 % 600 - 300))
        .chain([-0.0, 1.0, 1e16, 1.8446744073709552e19, 1e308, f64::MIN_POSITIVE, 5e-324])
        .collect();
    let aggregate_id = Uuid::new_v4().to_string();
    let decimals = event(&aggregate_id, 1, EventData::Json(json!({ "v": decimals })));
    let mut bytes = event(&aggregate_id, 2, EventData::Protobuf(vec![0, 1, 255]));
    bytes.metadata = EventMetadata {
        user_id: Some("user".to_string()),
        headers: [("$name".to_string(), "x".to_string())].into(),
        ..Default::default()
    };
    store.save_events(vec![decimals, bytes.clone()]).await.unwrap();
    let loaded = store.load_events(&aggregate_id, None).await.unwrap();
    assert_eq!(loaded[1].data, bytes.data);
    assert_eq!(loaded[1].metadata, bytes.metadata);
}

fn year(year: i32) -> DateTime<Utc> {
    Utc.with_ymd_and_hms(year, 1, 1, 0, 0, 0).unwrap()
}

#[tokio::test]
async fn test_sqlite_refuses_unreadable_data() {
    assert_refuses_unreadable_data(&sqlite().await).await;
}

#[tokio::test]
async fn test_postgres_refuses_unreadable_data() {
    if let Some(store) = postgres().await {
        assert_refuses_unreadable_data(&store).await;
    }
}

#[tokio::test]
async fn test_postgres_refuses_data_that_only_its_own_text_makes_unreadable() {
    if let Some(store) = postgres().await {
        let cases = [
            // PostgreSQL returns the shorter name first
            ("key order", json!({"v": {"!".repeat(40): 1, RESERVED: "x"}})),
            // PostgreSQL returns all 309 digits
            ("largest decimal", json!({"v": f64::MAX})),
        ];
        for (name, data) in cases {
            assert_refused(&store, name, |event| event.data = EventData::Json(data)).await;
        }
    }
}

#[tokio::test]
async fn test_postgres_refuses_the_reserved_name_in_headers() {
    if let Some(store) = postgres().await {
        for value in ["x", r#"{"a":"b"}"#] {
            assert_refused(&store, value, |event| {
                event.metadata.headers.insert(RESERVED.to_string(), value.to_string());
            })
            .await;
        }
    }
}

#[tokio::test]
async fn test_sqlite_keeps_the_reserved_name_in_headers() {
    let store = sqlite().await;
    let aggregate_id = Uuid::new_v4().to_string();
    let mut event = event(&aggregate_id, 1, EventData::Json(json!({})));
    event.metadata.headers.insert(RESERVED.to_string(), "x".to_string());
    store.save_events(vec![event.clone()]).await.unwrap();
    let loaded = store.load_events(&aggregate_id, None).await.unwrap();
    assert_eq!(loaded[0].metadata, event.metadata);
}

#[tokio::test]
async fn test_sqlite_refuses_an_unreadable_time() {
    let store = sqlite().await;
    for value in [-1, 10_000] {
        assert_refused(&store, "time", |event| event.timestamp = year(value)).await;
    }
}

#[tokio::test]
async fn test_sqlite_keeps_valid_data() {
    let store = sqlite().await;
    assert_keeps_valid_data(&store).await;
    for value in [0, 1, 9999] {
        let aggregate_id = Uuid::new_v4().to_string();
        let mut event = event(&aggregate_id, 1, EventData::Json(json!({})));
        event.timestamp = year(value);
        store.save_events(vec![event]).await.unwrap();
        let loaded = store.load_events(&aggregate_id, None).await.unwrap();
        assert_eq!(loaded[0].timestamp, year(value));
    }
}

#[tokio::test]
async fn test_postgres_keeps_valid_data() {
    if let Some(store) = postgres().await {
        assert_keeps_valid_data(&store).await;
    }
}
