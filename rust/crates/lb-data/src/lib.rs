//! `lb-data` — account library data layer of the Rust Local Box runtime:
//! rows + batches, recycle/exclude ledgers, category rules and scoring.

pub mod cats;
pub mod exclude;
mod local;
pub mod recycle;
pub mod rows;
pub mod rules;
