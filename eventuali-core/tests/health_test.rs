use eventuali_core::observability::{HealthConfig, HealthMonitorService, HealthReport};
use serde_json::json;

async fn report_for(connection_string: &str) -> HealthReport {
    let mut monitor = HealthMonitorService::new(HealthConfig::default());
    monitor.add_default_checkers(connection_string);
    monitor.run_health_checks().await.unwrap()
}

#[tokio::test]
async fn the_report_names_only_the_type_of_a_known_database() {
    for (connection_string, database_type) in [
        ("postgresql://ann:example-password@db.example/events", "postgresql"),
        ("sqlite:///example-password/events.db", "sqlite"),
    ] {
        let report = report_for(connection_string).await;

        assert!(!serde_json::to_string(&report).unwrap().contains("example-password"));
        assert_eq!(
            json!(report.components[0].details),
            json!({"database_type": database_type})
        );
    }
}

#[tokio::test]
async fn the_report_does_not_repeat_an_unsupported_connection_string() {
    for connection_string in [
        "mysql://ann:example-password@db.example/events",
        "example-password",
    ] {
        let report = report_for(connection_string).await;

        assert!(!serde_json::to_string(&report).unwrap().contains("example-password"));
        assert_eq!(report.components[0].message, "Unsupported database type");
    }
}
