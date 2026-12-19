//! SHA-1 hex helpers (the page shell/fingerprint hashes use SHA-1 like the Python tree).

pub fn sha1_hex(data: &[u8]) -> String {
    let digest = ring::digest::digest(&ring::digest::SHA1_FOR_LEGACY_USE_ONLY, data);
    hex::encode(digest.as_ref())
}

pub fn sha1_hex_prefix(data: &[u8], len: usize) -> String {
    let full = sha1_hex(data);
    full.chars().take(len).collect()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn sha1_matches_reference_vector() {
        assert_eq!(sha1_hex(b"abc"), "a9993e364706816aba3e25717850c26c9cd0d89d");
    }
}
