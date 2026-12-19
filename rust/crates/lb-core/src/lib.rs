//! `lb-core` — shared foundations of the Rust Local Box runtime: account-scoped
//! paths, Python-compatible JSON helpers, security boundaries, private local
//! capability files and cross-process ledger locks.

pub mod hash;
pub mod jsonio;
pub mod ledger;
pub mod paths;
pub mod private;
pub mod security;
