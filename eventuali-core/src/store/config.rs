use crate::{EventualiError, Result};
use serde::{Deserialize, Serialize};

/// PostgreSQL cuts longer identifiers without an error.
const MAX_TABLE_NAME_LENGTH: usize = 63;

/// Checks a table name before it becomes part of an SQL statement.
pub(crate) fn validate_table_name(name: &str) -> Result<()> {
    let valid = name.len() <= MAX_TABLE_NAME_LENGTH
        && name.starts_with(|c: char| c.is_ascii_alphabetic() || c == '_')
        && name.chars().all(|c| c.is_ascii_alphanumeric() || c == '_');

    if valid {
        Ok(())
    } else {
        Err(EventualiError::Configuration(format!(
            "Invalid table name {name:?}: use 1 to {MAX_TABLE_NAME_LENGTH} ASCII letters, digits or underscores, and do not start with a digit"
        )))
    }
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub enum EventStoreConfig {
    PostgreSQL {
        connection_string: String,
        max_connections: Option<u32>,
        table_name: Option<String>,
    },
    SQLite {
        database_path: String,
        max_connections: Option<u32>,
        table_name: Option<String>,
    },
}

impl EventStoreConfig {
    pub fn postgres(connection_string: String) -> Self {
        Self::PostgreSQL {
            connection_string,
            max_connections: None,
            table_name: None,
        }
    }

    pub fn postgres_with_pool(connection_string: String, max_connections: u32) -> Self {
        Self::PostgreSQL {
            connection_string,
            max_connections: Some(max_connections),
            table_name: None,
        }
    }

    pub fn sqlite(database_path: String) -> Self {
        Self::SQLite {
            database_path,
            max_connections: None,
            table_name: None,
        }
    }

    pub fn sqlite_with_pool(database_path: String, max_connections: u32) -> Self {
        Self::SQLite {
            database_path,
            max_connections: Some(max_connections),
            table_name: None,
        }
    }

    /// Sets the name of the events table. The default is `events`.
    ///
    /// A name has 1 to 63 ASCII letters, digits or underscores, and does not
    /// start with a digit. The store refuses any other name when it is created.
    ///
    /// Version 0.1.1 accepted more names on SQLite, for example `événements`,
    /// `ev$1` or a name of 64 characters. The data in such a table stays
    /// intact, but this version cannot open it until the table has a valid name.
    ///
    /// Reserved words such as `order` pass this check, but the database refuses
    /// them. On PostgreSQL, a name of 48 bytes or more can lose an index,
    /// because PostgreSQL cuts the index names to 63 bytes.
    pub fn with_table_name(mut self, table_name: String) -> Self {
        match &mut self {
            EventStoreConfig::PostgreSQL { table_name: t, .. } => *t = Some(table_name),
            EventStoreConfig::SQLite { table_name: t, .. } => *t = Some(table_name),
        }
        self
    }

    pub fn table_name(&self) -> &str {
        match self {
            EventStoreConfig::PostgreSQL { table_name, .. } |
            EventStoreConfig::SQLite { table_name, .. } => {
                table_name.as_deref().unwrap_or("events")
            }
        }
    }

    pub fn max_connections(&self) -> u32 {
        match self {
            EventStoreConfig::PostgreSQL { max_connections, .. } |
            EventStoreConfig::SQLite { max_connections, .. } => {
                max_connections.unwrap_or(10)
            }
        }
    }
}