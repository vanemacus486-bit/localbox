//! Cover thumbnail optimization (same policy as `cover_optimize.py`).
//!
//! * Downloaded JPEGs wider than `MAX_WIDTH` (360px) are scaled down.
//! * Migration scales existing JPEGs wider than `RESIZE_ABOVE` (480px) to
//!   360px, leaving smaller existing covers byte-identical.
//! * Non-JPEG/damaged files are preserved; resize failures fall back to the
//!   original bytes and migration failures keep the original file.
//! * Migration writes a same-directory temp file, fsyncs it, validates the
//!   output header and atomically replaces the target with sharing retries.
//!   A second run skips everything (360 <= 480) and interruption is safe.

use serde::Serialize;
use std::fs;
use std::io::Read;
use std::path::{Path, PathBuf};
use std::time::Duration;

pub const MAX_WIDTH: u32 = 360;
pub const RESIZE_ABOVE: u32 = 480;
pub const JPEG_QUALITY: u32 = 82;
pub const DEFAULT_WORKERS: usize = 4;
const HEADER_READ: u64 = 256 * 1024;

fn is_sof(marker: u8) -> bool {
    matches!(marker, 0xC0..=0xC3 | 0xC5..=0xC7 | 0xC9..=0xCB | 0xCD..=0xCF)
}

/// Return `(width, height)` from a JPEG SOF marker without decoding pixels.
pub fn jpeg_dimensions(data: &[u8]) -> Option<(u32, u32)> {
    if data.len() < 4 || &data[..2] != b"\xff\xd8" {
        return None;
    }
    let mut i = 2usize;
    let n = data.len();
    while i < n {
        while i < n && data[i] != 0xFF {
            i += 1;
        }
        while i < n && data[i] == 0xFF {
            i += 1;
        }
        if i >= n {
            return None;
        }
        let marker = data[i];
        i += 1;
        if marker == 0x01 || marker == 0xD8 || marker == 0xD9 || (0xD0..=0xD7).contains(&marker) {
            continue;
        }
        if marker == 0xDA || i + 2 > n {
            return None;
        }
        let seglen = u16::from_be_bytes([data[i], data[i + 1]]) as usize;
        if seglen < 2 {
            return None;
        }
        let end = i.checked_add(seglen)?;
        if end > n {
            return None;
        }
        if is_sof(marker) {
            if seglen < 7 {
                return None;
            }
            let height = u16::from_be_bytes([data[i + 3], data[i + 4]]) as u32;
            let width = u16::from_be_bytes([data[i + 5], data[i + 6]]) as u32;
            if width == 0 || height == 0 {
                return None;
            }
            return Some((width, height));
        }
        i = end;
    }
    None
}

fn file_dimensions(path: &Path) -> Option<(u32, u32)> {
    let size = fs::metadata(path).ok()?.len();
    let mut stream = fs::File::open(path).ok()?;
    let mut head = Vec::new();
    Read::by_ref(&mut stream)
        .take(size.min(HEADER_READ))
        .read_to_end(&mut head)
        .ok()?;
    if let Some(dims) = jpeg_dimensions(&head) {
        return Some(dims);
    }
    if size > head.len() as u64 && head.starts_with(&[0xFF, 0xD8]) {
        stream.read_to_end(&mut head).ok()?;
        return jpeg_dimensions(&head);
    }
    None
}

fn unique_suffix() -> String {
    use std::sync::atomic::{AtomicU64, Ordering};
    static COUNTER: AtomicU64 = AtomicU64::new(0);
    let n = COUNTER.fetch_add(1, Ordering::Relaxed);
    let t = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map(|d| d.as_nanos())
        .unwrap_or(0);
    format!("{:x}{:x}{:x}", std::process::id(), n, t)
}

fn unused_temp(parent: &Path, stem: &str, suffix: &str) -> PathBuf {
    let path = parent.join(format!(".{stem}.{}.tmp{suffix}", unique_suffix()));
    let _ = fs::remove_file(&path);
    path
}

fn replace_retry(from: &Path, to: &Path) -> Result<(), String> {
    let mut last = String::new();
    for attempt in 0..8 {
        match fs::rename(from, to) {
            Ok(()) => return Ok(()),
            Err(e) => {
                last = e.to_string();
                if attempt < 7 {
                    std::thread::sleep(Duration::from_millis(25 * (attempt + 1) as u64));
                }
            }
        }
    }
    Err(last)
}

fn fsync_file(path: &Path) -> Result<(), String> {
    let file = fs::OpenOptions::new()
        .read(true)
        .write(true)
        .open(path)
        .map_err(|e| e.to_string())?;
    file.sync_all().map_err(|e| e.to_string())
}

// ---------------- GDI+ backend (Windows built-in, no extra crate) ----------------

#[cfg(windows)]
mod gdi {
    use super::*;
    use std::ffi::c_void;
    use std::os::windows::ffi::OsStrExt;
    use std::sync::OnceLock;

    type Status = i32;

    #[repr(C)]
    struct StartupInput {
        version: u32,
        callback: *mut c_void,
        suppress_background: i32,
        suppress_external: i32,
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Clsid {
        data1: u32,
        data2: u16,
        data3: u16,
        data4: [u8; 8],
    }

    #[repr(C)]
    struct EncoderParameter {
        guid: Clsid,
        number: u32,
        kind: u32,
        value: *mut c_void,
    }

    #[repr(C)]
    struct EncoderParameters {
        count: u32,
        params: [EncoderParameter; 1],
    }

    const JPEG_ENCODER: Clsid = Clsid {
        data1: 0x557C_F401,
        data2: 0x1A04,
        data3: 0x11D3,
        data4: [0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E],
    };
    const QUALITY_GUID: Clsid = Clsid {
        data1: 0x1D5B_E4B5,
        data2: 0xFA4A,
        data3: 0x452D,
        data4: [0x9C, 0xDD, 0x5D, 0xB3, 0x51, 0x05, 0xE7, 0xEB],
    };

    #[link(name = "gdiplus")]
    extern "system" {
        fn GdiplusStartup(token: *mut usize, input: *const StartupInput, output: *mut c_void) -> Status;
        fn GdipCreateBitmapFromFile(filename: *const u16, bitmap: *mut *mut c_void) -> Status;
        fn GdipGetImageWidth(image: *mut c_void, width: *mut u32) -> Status;
        fn GdipGetImageHeight(image: *mut c_void, height: *mut u32) -> Status;
        fn GdipCreateBitmapFromScan0(
            width: i32,
            height: i32,
            stride: i32,
            format: i32,
            scan0: *mut c_void,
            bitmap: *mut *mut c_void,
        ) -> Status;
        fn GdipGetImageGraphicsContext(image: *mut c_void, graphics: *mut *mut c_void) -> Status;
        fn GdipSetInterpolationMode(graphics: *mut c_void, mode: i32) -> Status;
        fn GdipDrawImageRectI(
            graphics: *mut c_void,
            image: *mut c_void,
            x: i32,
            y: i32,
            width: i32,
            height: i32,
        ) -> Status;
        fn GdipSaveImageToFile(
            image: *mut c_void,
            filename: *const u16,
            clsid: *const Clsid,
            params: *const EncoderParameters,
        ) -> Status;
        fn GdipDisposeImage(image: *mut c_void) -> Status;
        fn GdipDeleteGraphics(graphics: *mut c_void) -> Status;
    }

    static TOKEN: OnceLock<Result<usize, String>> = OnceLock::new();

    fn ensure_startup() -> Result<(), String> {
        let value = TOKEN.get_or_init(|| {
            let input = StartupInput {
                version: 1,
                callback: std::ptr::null_mut(),
                suppress_background: 0,
                suppress_external: 0,
            };
            let mut token: usize = 0;
            let status = unsafe {
                GdiplusStartup(&mut token, &input, std::ptr::null_mut())
            };
            if status == 0 {
                Ok(token)
            } else {
                Err(format!("GdiplusStartup failed ({status})"))
            }
        });
        match value {
            Ok(_) => Ok(()),
            Err(e) => Err(e.clone()),
        }
    }

    fn wide(path: &Path) -> Vec<u16> {
        path.as_os_str().encode_wide().chain(Some(0)).collect()
    }

    struct ImageGuard(*mut c_void);
    impl Drop for ImageGuard {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe {
                    GdipDisposeImage(self.0);
                }
            }
        }
    }
    struct GraphicsGuard(*mut c_void);
    impl Drop for GraphicsGuard {
        fn drop(&mut self) {
            if !self.0.is_null() {
                unsafe {
                    GdipDeleteGraphics(self.0);
                }
            }
        }
    }

    fn save_jpeg(bitmap: *mut c_void, destination: &Path, quality: u32) -> Result<(), String> {
        let mut q = quality;
        let params = EncoderParameters {
            count: 1,
            params: [EncoderParameter {
                guid: QUALITY_GUID,
                number: 1,
                kind: 4, // EncoderParameterValueTypeLong
                value: &mut q as *mut u32 as *mut c_void,
            }],
        };
        let target = wide(destination);
        let status = unsafe {
            GdipSaveImageToFile(bitmap, target.as_ptr(), &JPEG_ENCODER, &params)
        };
        if status != 0 {
            Err(format!("GdipSaveImageToFile failed ({status})"))
        } else {
            Ok(())
        }
    }

    pub fn resize_jpeg_file(
        source: &Path,
        destination: &Path,
        max_width: u32,
        quality: u32,
    ) -> Result<(u32, u32), String> {
        ensure_startup()?;
        let mut bitmap: *mut c_void = std::ptr::null_mut();
        let source_wide = wide(source);
        let status = unsafe { GdipCreateBitmapFromFile(source_wide.as_ptr(), &mut bitmap) };
        if status != 0 || bitmap.is_null() {
            return Err(format!("cannot decode JPEG ({status})"));
        }
        let _bitmap = ImageGuard(bitmap);
        let mut width: u32 = 0;
        let mut height: u32 = 0;
        if unsafe { GdipGetImageWidth(bitmap, &mut width) } != 0
            || unsafe { GdipGetImageHeight(bitmap, &mut height) } != 0
            || width == 0
            || height == 0
        {
            return Err("cannot read JPEG dimensions".into());
        }
        let target_w = width.min(max_width) as i32;
        let target_h = (((height as u64 * target_w as u64) + width as u64 / 2) / width as u64)
            .max(1) as i32;
        let mut scaled: *mut c_void = std::ptr::null_mut();
        let status = unsafe {
            GdipCreateBitmapFromScan0(
                target_w,
                target_h,
                0,
                0x26200A,
                std::ptr::null_mut(),
                &mut scaled,
            )
        };
        if status != 0 || scaled.is_null() {
            return Err(format!("cannot allocate scaled bitmap ({status})"));
        }
        let _scaled = ImageGuard(scaled);
        let mut graphics: *mut c_void = std::ptr::null_mut();
        let status = unsafe { GdipGetImageGraphicsContext(scaled, &mut graphics) };
        if status != 0 || graphics.is_null() {
            return Err(format!("cannot create graphics context ({status})"));
        }
        let _graphics = GraphicsGuard(graphics);
        if unsafe { GdipSetInterpolationMode(graphics, 7) } != 0 {
            return Err("cannot set interpolation".into());
        }
        let status = unsafe { GdipDrawImageRectI(graphics, bitmap, 0, 0, target_w, target_h) };
        if status != 0 {
            return Err(format!("GdipDrawImageRectI failed ({status})"));
        }
        save_jpeg(scaled, destination, quality)?;
        Ok((target_w as u32, target_h as u32))
    }

    /// Test-only helper: encode a solid-colour JPEG of the requested size.
    #[cfg(test)]
    pub fn encode_test_jpeg(path: &Path, width: u32, height: u32) -> Result<(), String> {
        ensure_startup()?;
        let pixels = vec![0xFF20_80C0u32; (width * height) as usize];
        let mut bitmap: *mut c_void = std::ptr::null_mut();
        let status = unsafe {
            GdipCreateBitmapFromScan0(
                width as i32,
                height as i32,
                (width * 4) as i32,
                0x26200A,
                pixels.as_ptr() as *mut c_void,
                &mut bitmap,
            )
        };
        if status != 0 || bitmap.is_null() {
            return Err(format!("cannot allocate test bitmap ({status})"));
        }
        let _bitmap = ImageGuard(bitmap);
        save_jpeg(bitmap, path, 82)
    }
}

#[cfg(not(windows))]
mod gdi {
    use super::*;
    pub fn resize_jpeg_file(
        _source: &Path,
        _destination: &Path,
        _max_width: u32,
        _quality: u32,
    ) -> Result<(u32, u32), String> {
        Err("GDI+ cover resize is only available on Windows".into())
    }
}

pub fn resize_jpeg_file(
    source: &Path,
    destination: &Path,
    max_width: u32,
    quality: u32,
) -> Result<(u32, u32), String> {
    gdi::resize_jpeg_file(source, destination, max_width, quality)
}

/// Optimize freshly downloaded cover bytes and atomically publish them.
/// Resize failures fall back to the original bytes (never lose a cover);
/// only a failed atomic publish returns `Err`.
pub fn store_cover_download(path: &Path, bytes: &[u8]) -> Result<(), String> {
    let optimized = match jpeg_dimensions(bytes) {
        Some((width, _)) if width > MAX_WIDTH => resize_bytes(bytes, path.parent())
            .unwrap_or_else(|_| bytes.to_vec()),
        _ => bytes.to_vec(),
    };
    lb_core::jsonio::publish_bytes(path, &optimized)
}

fn resize_bytes(bytes: &[u8], parent: Option<&Path>) -> Result<Vec<u8>, String> {
    let folder = match parent {
        Some(parent) => parent.to_path_buf(),
        None => std::env::temp_dir(),
    };
    fs::create_dir_all(&folder).map_err(|e| e.to_string())?;
    let source = unused_temp(&folder, "cover-in", ".jpg");
    let destination = unused_temp(&folder, "cover-out", ".jpg");
    let result = (|| -> Result<Vec<u8>, String> {
        fs::write(&source, bytes).map_err(|e| e.to_string())?;
        resize_jpeg_file(&source, &destination, MAX_WIDTH, JPEG_QUALITY)?;
        let output = fs::read(&destination).map_err(|e| e.to_string())?;
        if output.is_empty() {
            return Err("resized cover is empty".into());
        }
        Ok(output)
    })();
    let _ = fs::remove_file(&source);
    let _ = fs::remove_file(&destination);
    result
}

#[derive(Debug, Clone, Default, Serialize)]
pub struct MigrationStats {
    pub dry_run: bool,
    pub scanned: usize,
    pub resized: usize,
    pub would_resize: usize,
    pub kept: usize,
    pub invalid: usize,
    pub failed: usize,
    pub ignored: usize,
    pub bytes_before: u64,
    pub bytes_after: u64,
    pub saved: u64,
    pub errors: Vec<String>,
}

enum Outcome {
    Resized { before: u64, after: u64 },
    WouldResize { before: u64 },
    Kept,
    Invalid,
    Failed { error: String },
}

fn valid_cover_name(name: &str) -> bool {
    let Some(stem) = name.strip_suffix(".jpg") else {
        return false;
    };
    (1..=24).contains(&stem.len()) && stem.bytes().all(|b| b.is_ascii_digit())
}

fn process_cover(path: &Path, dry_run: bool) -> Outcome {
    let before = match fs::metadata(path) {
        Ok(meta) => meta.len(),
        Err(e) => {
            return Outcome::Failed {
                error: format!("{}: {e}", path.display()),
            }
        }
    };
    let Some((width, _)) = file_dimensions(path) else {
        return Outcome::Invalid;
    };
    if width <= RESIZE_ABOVE {
        return Outcome::Kept;
    }
    if dry_run {
        return Outcome::WouldResize { before };
    }
    let parent = path.parent().unwrap_or_else(|| Path::new("."));
    let temporary = unused_temp(parent, "cover-opt", ".jpg");
    let result = (|| -> Result<(u64, u64), String> {
        let (new_w, new_h) = resize_jpeg_file(path, &temporary, MAX_WIDTH, JPEG_QUALITY)?;
        let out_meta = fs::metadata(&temporary).map_err(|e| e.to_string())?;
        if out_meta.len() == 0 {
            return Err("resized cover is empty".into());
        }
        if new_w > MAX_WIDTH {
            return Err("resized cover dimensions mismatch".into());
        }
        let header = fs::read(&temporary).map_err(|e| e.to_string())?;
        if jpeg_dimensions(&header) != Some((new_w, new_h)) {
            return Err("resized cover dimensions mismatch".into());
        }
        fsync_file(&temporary)?;
        replace_retry(&temporary, path)?;
        let after = fs::metadata(path).map_err(|e| e.to_string())?.len();
        Ok((before, after))
    })();
    let _ = fs::remove_file(&temporary);
    match result {
        Ok((before, after)) => Outcome::Resized { before, after },
        Err(e) => Outcome::Failed {
            error: format!("{}: {e}", path.display()),
        },
    }
}

/// Resize wide covers in place; safe to rerun, interrupt and run concurrently
/// with readers/writers (each file is published atomically).
pub fn migrate_covers(covers_dir: &Path, dry_run: bool, workers: usize) -> MigrationStats {
    let mut stats = MigrationStats {
        dry_run,
        ..MigrationStats::default()
    };
    let entries = match fs::read_dir(covers_dir) {
        Ok(entries) => entries,
        Err(_) => return stats,
    };
    let mut targets: Vec<PathBuf> = Vec::new();
    for entry in entries {
        let Ok(entry) = entry else { continue };
        let Ok(file_type) = entry.file_type() else {
            continue;
        };
        if !file_type.is_file() {
            continue;
        }
        let name = entry.file_name();
        let name = name.to_string_lossy();
        if valid_cover_name(&name) {
            targets.push(entry.path());
        } else {
            stats.ignored += 1;
        }
    }
    targets.sort();
    if targets.is_empty() {
        return stats;
    }
    let threads = workers.max(1).min(targets.len());
    let next = std::sync::atomic::AtomicUsize::new(0);
    let (sender, receiver) = std::sync::mpsc::channel::<Outcome>();
    std::thread::scope(|scope| {
        for _ in 0..threads {
            let sender = sender.clone();
            let next = &next;
            let targets = &targets;
            scope.spawn(move || loop {
                let index = next.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                let Some(path) = targets.get(index) else {
                    break;
                };
                if sender.send(process_cover(path, dry_run)).is_err() {
                    break;
                }
            });
        }
        drop(sender);
        for outcome in receiver {
            stats.scanned += 1;
            match outcome {
                Outcome::Resized { before, after } => {
                    stats.resized += 1;
                    stats.bytes_before += before;
                    stats.bytes_after += after;
                    stats.saved += before.saturating_sub(after);
                }
                Outcome::WouldResize { before } => {
                    stats.would_resize += 1;
                    stats.bytes_before += before;
                }
                Outcome::Kept => stats.kept += 1,
                Outcome::Invalid => stats.invalid += 1,
                Outcome::Failed { error } => {
                    stats.failed += 1;
                    if stats.errors.len() < 10 {
                        stats.errors.push(error);
                    }
                }
            }
        }
    });
    stats
}

#[cfg(all(test, windows))]
pub(crate) fn test_jpeg_bytes(width: u32, height: u32) -> Vec<u8> {
    let dir = std::env::temp_dir().join(format!(
        "lb-cover-testgen-{}-{}",
        std::process::id(),
        unique_suffix()
    ));
    let _ = fs::create_dir_all(&dir);
    let path = dir.join("test.jpg");
    gdi::encode_test_jpeg(&path, width, height).expect("encode test jpeg");
    let bytes = fs::read(&path).expect("read test jpeg");
    let _ = fs::remove_dir_all(&dir);
    bytes
}

#[cfg(test)]
mod tests {
    use super::*;

    fn scratch(name: &str) -> PathBuf {
        let dir = std::env::temp_dir().join(format!(
            "lb-cover-opt-{}-{name}-{}",
            std::process::id(),
            unique_suffix()
        ));
        let _ = fs::remove_dir_all(&dir);
        fs::create_dir_all(&dir).unwrap();
        dir
    }

    #[test]
    fn parses_jpeg_sof_dimensions() {
        let sample = [
            0xFF, 0xD8, // SOI
            0xFF, 0xE0, 0x00, 0x04, 0x00, 0x00, // APP0 empty
            0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x00, 0x20, 0x00, 0x40, 0x01, 0x01, 0x11,
            0x00, // truncated rest is fine
        ];
        assert_eq!(jpeg_dimensions(&sample), Some((64, 32)));
        assert_eq!(jpeg_dimensions(b"not a jpeg"), None);
        assert_eq!(jpeg_dimensions(&[0xFF, 0xD8, 0xFF, 0xC0]), None);
    }

    #[cfg(windows)]
    #[test]
    fn migration_resizes_wide_keeps_small_and_damaged_idempotently() {
        let dir = scratch("migrate");
        let wide = test_jpeg_bytes(1000, 600);
        let small = test_jpeg_bytes(400, 300);
        let wide_path = dir.join("1001.jpg");
        let small_path = dir.join("1002.jpg");
        let corrupt_path = dir.join("1003.jpg");
        fs::write(&wide_path, &wide).unwrap();
        fs::write(&small_path, &small).unwrap();
        fs::write(&corrupt_path, b"damaged cover bytes").unwrap();
        fs::write(dir.join("notes.jpg"), b"ignored").unwrap();

        let dry = migrate_covers(&dir, true, 2);
        assert_eq!(dry.would_resize, 1);
        assert_eq!(dry.kept, 1);
        assert_eq!(dry.invalid, 1);
        assert_eq!(dry.ignored, 1);
        assert_eq!(fs::read(&wide_path).unwrap(), wide);

        let applied = migrate_covers(&dir, false, 2);
        assert_eq!(applied.resized, 1, "{:?}", applied.errors);
        assert_eq!(applied.kept, 1);
        assert_eq!(applied.invalid, 1);
        assert_eq!(applied.failed, 0, "{:?}", applied.errors);
        assert!(applied.saved > 0);
        let resized = fs::read(&wide_path).unwrap();
        assert_eq!(jpeg_dimensions(&resized), Some((360, 216)));
        assert_eq!(fs::read(&small_path).unwrap(), small);
        assert_eq!(fs::read(&corrupt_path).unwrap(), b"damaged cover bytes");

        let again = migrate_covers(&dir, false, 2);
        assert_eq!(again.resized, 0);
        assert_eq!(again.failed, 0);
        assert_eq!(again.kept, 2);
        assert_eq!(again.invalid, 1);
        // No temp artifacts left behind.
        let leftovers: Vec<_> = fs::read_dir(&dir)
            .unwrap()
            .map(|e| e.unwrap().file_name().to_string_lossy().into_owned())
            .filter(|name| name.contains(".tmp"))
            .collect();
        assert!(leftovers.is_empty(), "{leftovers:?}");
        let _ = fs::remove_dir_all(&dir);
    }

    #[cfg(windows)]
    #[test]
    fn truncated_wide_jpeg_fails_without_touching_original() {
        let dir = scratch("truncated");
        // Valid SOF header claiming 1000x600 but no decodable image data.
        let truncated = vec![
            0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x02, 0x58, 0x03, 0xE8, 0x01, 0x01, 0x11,
            0x00, 0xFF, 0xD9, 0x00, 0x01,
        ];
        let path = dir.join("2001.jpg");
        fs::write(&path, &truncated).unwrap();
        assert_eq!(jpeg_dimensions(&truncated), Some((1000, 600)));
        let stats = migrate_covers(&dir, false, 1);
        assert_eq!(stats.scanned, 1);
        assert_eq!(stats.failed, 1, "{stats:?}");
        assert_eq!(stats.resized, 0);
        assert_eq!(fs::read(&path).unwrap(), truncated);
        let _ = fs::remove_dir_all(&dir);
    }

    #[cfg(windows)]
    #[test]
    fn store_download_only_resizes_wide_jpeg_and_falls_back() {
        let dir = scratch("download");
        let wide = test_jpeg_bytes(1000, 600);
        let small = test_jpeg_bytes(400, 300);
        let wide_path = dir.join("3001.jpg");
        store_cover_download(&wide_path, &wide).unwrap();
        assert_eq!(
            jpeg_dimensions(&fs::read(&wide_path).unwrap()),
            Some((360, 216))
        );
        let small_path = dir.join("3002.jpg");
        store_cover_download(&small_path, &small).unwrap();
        assert_eq!(fs::read(&small_path).unwrap(), small);
        let corrupt = b"not a jpeg at all";
        let corrupt_path = dir.join("3003.jpg");
        store_cover_download(&corrupt_path, corrupt).unwrap();
        assert_eq!(fs::read(&corrupt_path).unwrap(), corrupt);
        // Wide-looking header that cannot decode falls back to original bytes.
        let broken = vec![
            0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x02, 0x58, 0x03, 0x90, 0x01, 0x01, 0x11,
            0x00, 0xFF, 0xD9,
        ];
        let broken_path = dir.join("3004.jpg");
        store_cover_download(&broken_path, &broken).unwrap();
        assert_eq!(fs::read(&broken_path).unwrap(), broken);
        let _ = fs::remove_dir_all(&dir);
    }
}
