use base64::{engine::general_purpose, Engine as _};
use eventuali_core::security::{
    random_bytes, EncryptedEventData, EventEncryption, EventSigner, KeyManager, RbacManager, SecurityLevel,
    SignatureAlgorithm, SignedEvent, SigningKeyManager,
};
use eventuali_core::{Event, EventData};
use std::collections::HashSet;
use std::panic::{catch_unwind, AssertUnwindSafe};
use std::time::Instant;

fn create_user(rbac: &mut RbacManager, username: &str) -> String {
    rbac.create_user(
        username.to_string(),
        format!("{username}@example.com"),
        SecurityLevel::Internal,
    )
    .unwrap()
}

/// A manager with the user "ann", whose password is "right password"
fn manager_with_ann() -> (RbacManager, String) {
    let mut rbac = RbacManager::new();
    let user_id = create_user(&mut rbac, "ann");
    rbac.set_password(&user_id, "right password").unwrap();
    (rbac, user_id)
}

fn json_data() -> EventData {
    EventData::Json(serde_json::json!({"name": "Ann", "amount": 42}))
}

#[test]
fn refused_logins_give_the_same_error() {
    let (mut rbac, _) = manager_with_ann();
    create_user(&mut rbac, "user without a password");

    let logins = [
        ("ann", "wrong password"),
        ("ann", ""),
        ("user without a password", "any password"),
        ("user without a password", ""),
        ("unknown user", "right password"),
    ];
    let results = logins.map(|(username, password)| {
        rbac.authenticate(username, password, None)
            .map(|_| "logged in".to_string())
            .unwrap_or_else(|error| error.to_string())
    });

    assert_eq!(results, ["Authentication error: Invalid credentials"; 5]);
}

#[test]
fn a_new_password_replaces_the_old_one() {
    let (mut rbac, user_id) = manager_with_ann();

    rbac.set_password(&user_id, "new password").unwrap();

    assert!(rbac.authenticate("ann", "new password", None).is_ok());
    assert!(rbac.authenticate("ann", "right password", None).is_err());
}

#[test]
fn set_password_refuses_an_empty_password_and_an_unknown_user() {
    let (mut rbac, user_id) = manager_with_ann();

    let results = [
        rbac.set_password(&user_id, "").is_err(),
        rbac.set_password("unknown", "password").is_err(),
    ];

    assert_eq!(results, [true, true]);
}

/// A fast refusal would show which usernames exist
#[test]
fn login_of_an_unknown_user_takes_as_long_as_a_wrong_password() {
    let (mut rbac, _) = manager_with_ann();
    let mut fastest_login = |username: &str| {
        (0..3)
            .map(|_| {
                let start = Instant::now();
                assert!(rbac.authenticate(username, "wrong password", None).is_err());
                start.elapsed()
            })
            .min()
            .unwrap()
    };

    let known = fastest_login("ann");
    let unknown = fastest_login("unknown user");

    assert!(unknown > known / 3, "unknown: {unknown:?}, known: {known:?}");
}

#[test]
fn session_tokens_have_32_random_bytes() {
    let (mut rbac, _) = manager_with_ann();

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

/// A constant, a counter or a clock leaves some byte positions with few values
#[test]
fn every_byte_of_nonces_and_random_bytes_changes() {
    let encryption = EventEncryption::with_key("key".to_string(), vec![1; 32]).unwrap();
    let nonces: Vec<_> = (0..256)
        .map(|_| encryption.encrypt_event_data(&json_data()).unwrap().iv)
        .collect();
    let random: Vec<_> = (0..256).map(|_| random_bytes(32).unwrap()).collect();

    let fewest_values = [nonces, random].map(|samples| {
        (0..samples[0].len())
            .map(|position| {
                let values: HashSet<_> = samples.iter().map(|bytes| bytes[position]).collect();
                values.len()
            })
            .min()
            .unwrap()
    });

    assert!(fewest_values.iter().all(|&values| values > 64), "{fewest_values:?}");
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
    let (mut rbac, _) = manager_with_ann();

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
