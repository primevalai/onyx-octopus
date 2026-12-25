//! Security module providing encryption, digital signatures, audit trails, RBAC, and GDPR compliance

pub mod encryption;
pub mod rbac;
pub mod audit;
pub mod gdpr;
pub mod signatures;
pub mod retention;
pub mod vulnerability;

use crate::{EventualiError, Result};

/// Get random bytes from the operating system, for keys, tokens, nonces and salts
pub fn random_bytes(length: usize) -> Result<Vec<u8>> {
    let mut bytes = vec![0; length];
    getrandom::fill(&mut bytes).map_err(random_source_error)?;
    Ok(bytes)
}

fn random_source_error(error: getrandom::Error) -> EventualiError {
    EventualiError::InvalidState(format!("The system gave no random bytes: {error}"))
}

pub use encryption::{
    EventEncryption, KeyManager, EncryptionKey, EncryptedEventData, EncryptionAlgorithm
};

pub use rbac::{
    RbacManager, User, Role, Permission, Session, SecurityLevel, 
    AccessDecision, AuditEntry, AccessPolicy, PolicyCondition, PolicyEffect
};

pub use audit::{
    AuditManager, AuditTrailEntry, AuditEventType, AuditOutcome, RiskLevel,
    DataClassification, ComplianceTag, AuditSearchCriteria, ComplianceReport,
    IntegrityStatus, RiskSummary, RetentionPolicy, ComplianceSettings
};

pub use gdpr::{
    GdprManager, DataSubject, ProcessingActivity, ConsentRecord, LawfulBasis,
    BreachNotification, DataProtectionImpactAssessment, SubjectRightsRequest,
    DataExportRecord, DeletionRecord, GdprComplianceStatus, GdprComplianceReport,
    PersonalDataType, DataClassification as GdprDataClassification, LawfulBasisType,
    ConsentStatus, ConsentMethod, ConsentEvidence, DataSubjectRight, RequestStatus,
    BreachType, ExportFormat, DisposalMethod, ComplexityLevel, ResponseMethod
};

pub use signatures::{
    EventSigner, SigningKeyManager, SigningKey, SignatureAlgorithm, 
    EventSignature, SignedEvent
};

pub use retention::{
    RetentionPolicyManager, RetentionPeriod, DeletionMethod,
    DataCategory, RetentionEnforcementResult, LegalHold, LegalHoldStatus,
    EventDataClassification
};

pub use vulnerability::{
    VulnerabilityScanner, VulnerabilityScanResult, VulnerabilityFinding,
    VulnerabilityCategory, VulnerabilitySeverity, VulnerabilityStatus,
    PenetrationTestFramework, PenetrationTest, AttackScenario, AttackType
};

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_random_source_error() {
        let error = random_source_error(getrandom::Error::UNSUPPORTED);

        assert!(matches!(error, EventualiError::InvalidState(_)));
    }
}
