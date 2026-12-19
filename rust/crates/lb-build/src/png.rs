//! Tiny PNG writer/reader used by `stamp.png` and `progress.png`.
//!
//! Mirrors the `_png(w, h)` helper in `bridge_progress.py` / `write_stamp` in
//! `douyin_lib.py`: a solid black 8-bit RGB image where the *dimensions* carry
//! the value the page reads back through `img.naturalWidth/Height` (the page
//! cannot fetch local files, but it can load and measure images).

use flate2::write::ZlibEncoder;
use flate2::Compression;
use std::io::Write;
use std::path::Path;

const PNG_SIGNATURE: [u8; 8] = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];

fn push_chunk(out: &mut Vec<u8>, tag: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    out.extend_from_slice(tag);
    out.extend_from_slice(data);
    let mut crc = crc32fast::Hasher::new();
    crc.update(tag);
    crc.update(data);
    out.extend_from_slice(&crc.finalize().to_be_bytes());
}

/// Encode a solid black `width`×`height` 8-bit RGB PNG (filter byte 0 per row,
/// zlib-compressed IDAT, CRC32 chunks) — same structure as Python `_png(w, h)`.
pub fn encode_png(width: u32, height: u32) -> Vec<u8> {
    // raw = b"".join(b"\x00" + b"\x00\x00\x00" * w for _ in range(h))
    // i.e. every scanline is `1 + 3 * width` zero bytes (filter 0, black RGB).
    let stride = 1usize + 3 * width as usize;
    let raw = vec![0u8; stride * height as usize];

    let mut encoder = ZlibEncoder::new(Vec::new(), Compression::best());
    if encoder.write_all(&raw).is_err() {
        // Writing into a Vec cannot fail; keep the fallback harmless anyway.
        return Vec::new();
    }
    let idat = match encoder.finish() {
        Ok(bytes) => bytes,
        Err(_) => return Vec::new(),
    };

    let mut out = Vec::with_capacity(64 + idat.len());
    out.extend_from_slice(&PNG_SIGNATURE);

    // IHDR: width, height, bit depth 8, colour type 2 (truecolour), 0, 0, 0
    let mut ihdr = [0u8; 13];
    ihdr[..4].copy_from_slice(&width.to_be_bytes());
    ihdr[4..8].copy_from_slice(&height.to_be_bytes());
    ihdr[8] = 8;
    ihdr[9] = 2;
    ihdr[10] = 0;
    ihdr[11] = 0;
    ihdr[12] = 0;
    push_chunk(&mut out, b"IHDR", &ihdr);
    push_chunk(&mut out, b"IDAT", &idat);
    push_chunk(&mut out, b"IEND", &[]);
    out
}

/// Read width/height from a PNG's IHDR (None when not a PNG).
pub fn png_dimensions(bytes: &[u8]) -> Option<(u32, u32)> {
    if bytes.len() < PNG_SIGNATURE.len() || bytes[..8] != PNG_SIGNATURE {
        return None;
    }
    let mut offset = 8usize;
    while offset + 8 <= bytes.len() {
        let length = u32::from_be_bytes(bytes[offset..offset + 4].try_into().ok()?) as usize;
        let tag = &bytes[offset + 4..offset + 8];
        let data_start = offset + 8;
        let data_end = data_start.checked_add(length)?;
        if data_end.checked_add(4)? > bytes.len() {
            return None; // truncated chunk
        }
        if tag == b"IHDR" {
            if length < 8 {
                return None;
            }
            let width = u32::from_be_bytes(bytes[data_start..data_start + 4].try_into().ok()?);
            let height = u32::from_be_bytes(bytes[data_start + 4..data_start + 8].try_into().ok()?);
            return Some((width, height));
        }
        if tag == b"IEND" {
            return None;
        }
        offset = data_end + 4; // skip payload + CRC
    }
    None
}

/// `stamp.png`: w = 100 + v % 400, h = 100 + (v // 400) % 400 (`write_stamp`).
pub fn write_stamp(data_dir: &Path, value: u64) -> Result<(), String> {
    let width = 100 + (value % 400) as u32;
    let height = 100 + ((value / 400) % 400) as u32;
    let png = encode_png(width, height);
    if !data_dir.exists() {
        std::fs::create_dir_all(data_dir).map_err(|e| format!("{}: {e}", data_dir.display()))?;
    }
    let path = data_dir.join("stamp.png");
    lb_core::jsonio::publish_bytes(&path, &png)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::io::Read;

    #[test]
    fn encode_produces_png_structure() {
        let png = encode_png(7, 3);
        assert_eq!(&png[..8], &PNG_SIGNATURE);
        // IHDR chunk: length 13, tag, 8,2,0,0,0
        assert_eq!(&png[8..12], &13u32.to_be_bytes());
        assert_eq!(&png[12..16], b"IHDR");
        assert_eq!(u32::from_be_bytes(png[16..20].try_into().unwrap()), 7);
        assert_eq!(u32::from_be_bytes(png[20..24].try_into().unwrap()), 3);
        assert_eq!(&png[24..29], &[8, 2, 0, 0, 0]);
        // CRC over tag+data
        let mut crc = crc32fast::Hasher::new();
        crc.update(&png[12..29]);
        assert_eq!(
            u32::from_be_bytes(png[29..33].try_into().unwrap()),
            crc.finalize()
        );
        // Ends with an empty IEND chunk.
        assert_eq!(
            &png[png.len() - 12..],
            &[0, 0, 0, 0, b'I', b'E', b'N', b'D', 0xae, 0x42, 0x60, 0x82]
        );
        assert_eq!(png_dimensions(&png), Some((7, 3)));
    }

    #[test]
    fn idat_decompresses_to_filter_zero_rows() {
        let (w, h) = (5u32, 2u32);
        let png = encode_png(w, h);
        // Locate IDAT
        let mut offset = 8usize;
        let mut idat = Vec::new();
        while offset + 8 <= png.len() {
            let len = u32::from_be_bytes(png[offset..offset + 4].try_into().unwrap()) as usize;
            let tag = &png[offset + 4..offset + 8];
            if tag == b"IDAT" {
                idat.extend_from_slice(&png[offset + 8..offset + 8 + len]);
            }
            offset += 12 + len;
        }
        let mut decoder = flate2::read::ZlibDecoder::new(&idat[..]);
        let mut raw = Vec::new();
        decoder.read_to_end(&mut raw).unwrap();
        assert_eq!(raw.len(), (1 + 3 * w as usize) * h as usize);
        assert!(raw.iter().all(|b| *b == 0));
        assert!(raw.chunks(1 + 3 * w as usize).all(|row| row[0] == 0));
    }

    #[test]
    fn dimensions_reject_non_png_and_truncated() {
        assert_eq!(png_dimensions(b"not a png at all"), None);
        assert_eq!(png_dimensions(&[]), None);
        let png = encode_png(11, 13);
        assert_eq!(png_dimensions(&png[..20]), None);
        // A PNG with the signature but no IHDR.
        let mut broken = Vec::from(PNG_SIGNATURE);
        push_chunk(&mut broken, b"IDAT", b"x");
        assert_eq!(png_dimensions(&broken), None);
    }

    #[test]
    fn dimensions_round_trip_for_progress_range() {
        for value in [0u32, 1, 399, 400, 159_998, 159_999] {
            let n = value as i64;
            let w = (100 + n % 400) as u32;
            let h = (100 + (n / 400) % 400) as u32;
            assert_eq!(png_dimensions(&encode_png(w, h)), Some((w, h)));
        }
    }

    #[test]
    fn write_stamp_encodes_value_in_dimensions() {
        let dir = std::env::temp_dir().join(format!("lb-png-test-{}", std::process::id()));
        let _ = std::fs::remove_dir_all(&dir);
        write_stamp(&dir, 1234).unwrap();
        let bytes = std::fs::read(dir.join("stamp.png")).unwrap();
        assert_eq!(
            png_dimensions(&bytes),
            Some((100 + 1234 % 400, 100 + (1234 / 400) % 400))
        );
        write_stamp(&dir, 0).unwrap();
        let bytes = std::fs::read(dir.join("stamp.png")).unwrap();
        assert_eq!(png_dimensions(&bytes), Some((100, 100)));
        let _ = std::fs::remove_dir_all(&dir);
    }
}
