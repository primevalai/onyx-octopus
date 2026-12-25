use base64::{engine::general_purpose, Engine as _};
use eventuali_core::security::{
    EncryptedEventData, EventEncryption, EventSigner, KeyManager, RbacManager, SecurityLevel,
    SignatureAlgorithm, SignedEvent, SigningKeyManager,
};
use eventuali_core::{Event, EventData};
use std::collections::HashSet;
use std::panic::{catch_unwind, AssertUnwindSafe};

fn manager_with_user(username: &str) -> RbacManager {
    let mut rbac = RbacManager::new();
    rbac.create_user(
        username.to_string(),
        format!("{username}@example.com"),
        SecurityLevel::Internal,
    )
    .unwrap();
    rbac
}

fn json_data() -> EventData {
    EventData::Json(serde_json::json!({"name": "Ann", "amount": 42}))
}

#[test]
fn session_tokens_have_32_random_bytes() {
    let mut rbac = manager_with_user("ann");

    let mut tokens = HashSet::new();
    for _ in 0..20 {
        let token = rbac.authenticate("ann", "right password", None).unwrap();
        let random_part = token.strip_prefix("eventuali_token_").unwrap();
        let bytes = general_purpose::URL_SAFE_NO_PAD
            .decode(random_part)
            .unwrap_or_default();
        assert_eq!(bytes.len(), 32, "token: {token}");
        tokens.insert(token);
    }

    assert_eq!(tokens.len(), 20);
}

#[test]
fn nonces_do_not_follow_from_the_clock() {
    let encryption = EventEncryption::with_key("key".to_string(), vec![1; 32]).unwrap();

    let predictable = (0..100)
        .filter(|_| {
            let nonce = encryption.encrypt_event_data(&json_data()).unwrap().iv;
            let first = u64::from_be_bytes(nonce[..8].try_into().unwrap());
            let last = first.wrapping_mul(1103515245).wrapping_add(12345) % (1u64 << 31);
            nonce[8..] == (last as u32).to_be_bytes()
        })
        .count();

    assert_eq!(predictable, 0);
}

#[test]
fn malformed_nonce_returns_an_error() {
    let encryption = EventEncryption::with_key("key".to_string(), vec![1; 32]).unwrap();
    let sealed = encryption.encrypt_event_data(&json_data()).unwrap();

    for length in [0, 3, 11, 13] {
        let mut malformed = sealed.clone();
        malformed.iv.resize(length, 0);

        let result = catch_unwind(AssertUnwindSafe(|| {
            encryption.decrypt_event_data(&malformed)
        }));

        assert!(matches!(result, Ok(Err(_))), "nonce of {length} bytes");
    }
}

#[test]
fn encryption_key_of_a_wrong_length_is_refused() {
    for length in [0, 5, 31, 33] {
        let result = EventEncryption::with_key("key".to_string(), vec![1; length]);

        assert!(result.is_err(), "key of {length} bytes");
    }
}

#[test]
fn empty_signing_key_is_refused() {
    assert!(EventSigner::with_key("key".to_string(), Vec::new()).is_err());
}

#[test]
fn second_user_with_the_same_name_is_refused() {
    let mut rbac = manager_with_user("ann");

    let second = rbac.create_user(
        "ann".to_string(),
        "other@example.com".to_string(),
        SecurityLevel::Internal,
    );

    assert!(second.is_err());
    assert_eq!(rbac.get_system_stats()["total_users"], 1);
}

#[test]
fn signatures_verify_after_storage() {
    let signer = EventSigner::with_key("key".to_string(), vec![1; 32]).unwrap();

    let failed = (0..200)
        .filter(|_| {
            let mut event = Event::new(
                "user-1".to_string(),
                "User".to_string(),
                "UserRegistered".to_string(),
                1,
                1,
                json_data(),
            );
            for header in 0..5 {
                event
                    .metadata
                    .headers
                    .insert(format!("header-{header}"), "value".to_string());
            }
            let stored = signer.sign_event(&event).unwrap().to_base64();
            let loaded = SignedEvent::from_base64(&stored).unwrap();
            !signer.verify_signature(&loaded).unwrap()
        })
        .count();

    assert_eq!(failed, 0);
}

/// Limited to the files that make secrets. Other security files use the clock for timestamps.
#[test]
fn secrets_do_not_use_the_clock_or_the_process() {
    let sources = [
        ("encryption.rs", include_str!("../src/security/encryption.rs")),
        ("rbac.rs", include_str!("../src/security/rbac.rs")),
        ("signatures.rs", include_str!("../src/security/signatures.rs")),
    ];

    let found: Vec<_> = sources
        .iter()
        .flat_map(|(file, source)| {
            ["SystemTime", "DefaultHasher", "process::id"]
                .into_iter()
                .filter(|name| source.contains(name))
                .map(move |name| format!("{file}: {name}"))
        })
        .collect();

    assert_eq!(found, Vec::<String>::new());
}

#[test]
fn data_encrypted_by_version_0_1_1_can_be_read() {
    let key = KeyManager::derive_key_from_password(
        "compat-key".to_string(),
        "compat-password",
        b"compat-salt",
    )
    .unwrap();
    let encryption = EventEncryption::with_key("compat-key".to_string(), key.key_data).unwrap();
    let sealed =
        EncryptedEventData::from_base64(include_str!("fixtures/v0_1_1_encrypted.txt")).unwrap();

    assert_eq!(encryption.decrypt_event_data(&sealed).unwrap(), json_data());
}

#[test]
fn signatures_of_version_0_1_1_verify() {
    let signed_events = [
        (SignatureAlgorithm::HmacSha256, include_str!("fixtures/v0_1_1_sha256_0_headers.txt")),
        (SignatureAlgorithm::HmacSha256, include_str!("fixtures/v0_1_1_sha256_1_headers.txt")),
        (SignatureAlgorithm::HmacSha512, include_str!("fixtures/v0_1_1_sha512_0_headers.txt")),
        (SignatureAlgorithm::HmacSha512, include_str!("fixtures/v0_1_1_sha512_1_headers.txt")),
    ];

    for (algorithm, stored) in signed_events {
        let mut keys = SigningKeyManager::new();
        keys.add_key(
            SigningKeyManager::derive_key_from_password(
                "compat-key".to_string(),
                "compat-password",
                b"compat-salt",
                algorithm,
            )
            .unwrap(),
        )
        .unwrap();
        let signed = SignedEvent::from_base64(stored).unwrap();

        assert!(EventSigner::new(keys).verify_signature(&signed).unwrap());
    }
}
