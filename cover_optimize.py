"""Keep local cover thumbnails small without touching full-size playback media.

Policy (shared with the Rust builder):
  * new JPEG downloads wider than ``MAX_WIDTH`` (360px) are scaled down;
  * migration scales existing JPEGs wider than ``RESIZE_ABOVE`` (480px) to
    360px, leaving smaller existing covers byte-identical and avoiding
    re-encoding an already migrated cover;
  * non-JPEG or damaged files are left byte-for-byte untouched;
  * every write goes to a same-directory temp file and is atomically replaced
    (with the same Windows sharing retry as the page writer); on any failure the
    original file is kept.

Image coding uses Windows' built-in GDI+ (``gdiplus.dll``) through ``ctypes``,
so the Python engine needs no Pillow/extra package on the target machine.

Migration entry (respects BRIDGE_HOME / BRIDGE_ACCOUNT_ID and LOCALBOX_ENGINE):
    venv\\Scripts\\python.exe cover_optimize.py --dry-run
    venv\\Scripts\\python.exe cover_optimize.py
"""
from __future__ import annotations

import argparse
import atexit
import ctypes
import os
import re
import struct
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

MAX_WIDTH = 360
RESIZE_ABOVE = 480
JPEG_QUALITY = 82
WORKERS = 4

_SOF_MARKERS = set(range(0xC0, 0xC4)) | set(range(0xC5, 0xC8)) | set(range(0xC9, 0xCC)) | set(range(0xCD, 0xD0))
_HEADER_READ = 256 * 1024
_COVER_NAME = re.compile(r"[0-9]{1,24}\.jpg\Z")


def jpeg_dimensions(data: bytes) -> tuple[int, int] | None:
    """Return (width, height) from a JPEG's SOF marker, or None if unreadable."""
    if len(data) < 4 or data[0:2] != b"\xff\xd8":
        return None
    i = 2
    n = len(data)
    while i < n:
        while i < n and data[i] != 0xFF:
            i += 1
        while i < n and data[i] == 0xFF:
            i += 1
        if i >= n:
            return None
        marker = data[i]
        i += 1
        if marker in (0x01, 0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if marker == 0xDA:  # start of scan: no SOF before image data
            return None
        if i + 2 > n:
            return None
        seglen = struct.unpack(">H", data[i:i + 2])[0]
        if seglen < 2:
            return None
        end = i + seglen
        if end > n:
            return None
        if marker in _SOF_MARKERS:
            if seglen < 7:
                return None
            height, width = struct.unpack(">HH", data[i + 3:i + 7])
            if width == 0 or height == 0:
                return None
            return width, height
        i = end
    return None


def jpeg_dimensions_file(path: Path) -> tuple[int, int] | None:
    """Read only the JPEG header for the common case; damaged files return None."""
    try:
        size = path.stat().st_size
        with path.open("rb") as stream:
            head = stream.read(min(size, _HEADER_READ))
            dims = jpeg_dimensions(head)
            if dims is None and size > len(head) and head.startswith(b"\xff\xd8"):
                rest = stream.read()
                dims = jpeg_dimensions(head + rest)
            return dims
    except OSError:
        return None


# ---------------- atomic file writes ----------------

def _replace_retry(temporary: Path, target: Path) -> None:
    """Readers may briefly hold a Windows file without delete sharing."""
    for attempt in range(8):
        try:
            os.replace(temporary, target)
            return
        except PermissionError:
            if attempt == 7:
                raise
            time.sleep(0.025 * (attempt + 1))


def atomic_write_bytes(path: Path, data: bytes) -> None:
    """Temp file in the target directory, fsync, then replace with retry."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    temporary = Path(name)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        _replace_retry(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _unused_temp(parent: Path, *, suffix: str = ".tmp.jpg") -> Path:
    fd, name = tempfile.mkstemp(prefix=".cover-", suffix=suffix, dir=str(parent))
    os.close(fd)
    path = Path(name)
    path.unlink(missing_ok=True)
    return path


# ---------------- GDI+ backend (no third-party imaging dependency) ----------------

_GDI_LOCK = threading.Lock()
_GDI_TOKEN = None
_GDI_ERROR = None


class _StartupInput(ctypes.Structure):
    _fields_ = [("GdiplusVersion", ctypes.c_uint32),
                ("DebugEventCallback", ctypes.c_void_p),
                ("SuppressBackgroundThread", ctypes.c_int),
                ("SuppressExternalCodecs", ctypes.c_int)]


class _Clsid(ctypes.Structure):
    _fields_ = [("Data1", ctypes.c_uint32), ("Data2", ctypes.c_uint16),
                ("Data3", ctypes.c_uint16), ("Data4", ctypes.c_ubyte * 8)]


class _EncoderParameter(ctypes.Structure):
    _fields_ = [("Guid", _Clsid), ("NumberOfValues", ctypes.c_uint32),
                ("Type", ctypes.c_uint32), ("Value", ctypes.c_void_p)]


class _EncoderParameters(ctypes.Structure):
    _fields_ = [("Count", ctypes.c_uint32), ("Parameter", _EncoderParameter * 1)]


_JPEG_ENCODER = _Clsid(0x557CF401, 0x1A04, 0x11D3,
                       (ctypes.c_ubyte * 8)(0x9A, 0x73, 0x00, 0x00, 0xF8, 0x1E, 0xF3, 0x2E))
_QUALITY_GUID = _Clsid(0x1D5BE4B5, 0xFA4A, 0x452D,
                       (ctypes.c_ubyte * 8)(0x9C, 0xDD, 0x5D, 0xB3, 0x51, 0x05, 0xE7, 0xEB))


def _ensure_gdiplus():
    global _GDI_TOKEN, _GDI_ERROR
    if _GDI_TOKEN is not None:
        return _GDI_TOKEN
    if _GDI_ERROR is not None:
        raise RuntimeError(_GDI_ERROR)
    with _GDI_LOCK:
        if _GDI_TOKEN is not None:
            return _GDI_TOKEN
        if _GDI_ERROR is not None:
            raise RuntimeError(_GDI_ERROR)
        try:
            dll = ctypes.WinDLL("gdiplus")
            uint = ctypes.c_uint32
            pvoid = ctypes.c_void_p
            dll.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_size_t),
                                           ctypes.POINTER(_StartupInput), pvoid]
            dll.GdiplusStartup.restype = uint
            dll.GdiplusShutdown.argtypes = [ctypes.c_size_t]
            dll.GdipCreateBitmapFromFile.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(pvoid)]
            dll.GdipCreateBitmapFromFile.restype = uint
            dll.GdipGetImageWidth.argtypes = [pvoid, ctypes.POINTER(uint)]
            dll.GdipGetImageWidth.restype = uint
            dll.GdipGetImageHeight.argtypes = [pvoid, ctypes.POINTER(uint)]
            dll.GdipGetImageHeight.restype = uint
            dll.GdipCreateBitmapFromScan0.argtypes = [ctypes.c_int, ctypes.c_int,
                                                      ctypes.c_int, ctypes.c_int,
                                                      pvoid, ctypes.POINTER(pvoid)]
            dll.GdipCreateBitmapFromScan0.restype = uint
            dll.GdipGetImageGraphicsContext.argtypes = [pvoid, ctypes.POINTER(pvoid)]
            dll.GdipGetImageGraphicsContext.restype = uint
            dll.GdipSetInterpolationMode.argtypes = [pvoid, ctypes.c_int]
            dll.GdipSetInterpolationMode.restype = uint
            dll.GdipDrawImageRectI.argtypes = [pvoid, pvoid, ctypes.c_int, ctypes.c_int,
                                               ctypes.c_int, ctypes.c_int]
            dll.GdipDrawImageRectI.restype = uint
            dll.GdipSaveImageToFile.argtypes = [pvoid, ctypes.c_wchar_p,
                                                ctypes.POINTER(_Clsid),
                                                ctypes.POINTER(_EncoderParameters)]
            dll.GdipSaveImageToFile.restype = uint
            dll.GdipDisposeImage.argtypes = [pvoid]
            dll.GdipDisposeImage.restype = uint
            dll.GdipDeleteGraphics.argtypes = [pvoid]
            dll.GdipDeleteGraphics.restype = uint
            token = ctypes.c_size_t()
            info = _StartupInput(1, None, 0, 0)
            status = dll.GdiplusStartup(ctypes.byref(token), ctypes.byref(info), None)
            if status != 0:
                raise OSError("GdiplusStartup failed (%s)" % status)
            globals()["_GDI"] = dll
            globals()["_GDI_TOKEN"] = token.value
            _GDI_TOKEN = token.value
            atexit.register(_shutdown_gdiplus)
            return _GDI_TOKEN
        except Exception as exc:  # missing DLL on non-Windows / damaged system
            _GDI_ERROR = "GDI+ cover resize unavailable: %s" % exc
            raise RuntimeError(_GDI_ERROR) from exc


def _shutdown_gdiplus():
    global _GDI_TOKEN
    if _GDI_TOKEN is None:
        return
    try:
        _GDI.GdiplusShutdown(ctypes.c_size_t(_GDI_TOKEN))
    except Exception:
        pass
    _GDI_TOKEN = None


def _save_jpeg(bitmap, destination: Path, quality: int = JPEG_QUALITY) -> None:
    dll = _GDI
    q = ctypes.c_uint32(int(quality))
    params = _EncoderParameters()
    params.Count = 1
    params.Parameter[0].Guid = _QUALITY_GUID
    params.Parameter[0].NumberOfValues = 1
    params.Parameter[0].Type = 4  # EncoderParameterValueTypeLong
    params.Parameter[0].Value = ctypes.cast(ctypes.pointer(q), ctypes.c_void_p)
    status = dll.GdipSaveImageToFile(bitmap, str(destination),
                                     ctypes.byref(_JPEG_ENCODER), ctypes.byref(params))
    if status != 0:
        raise OSError("GdipSaveImageToFile failed (%s)" % status)


def resize_jpeg_file(source: Path, destination: Path, max_width: int = MAX_WIDTH,
                     quality: int = JPEG_QUALITY) -> tuple[int, int]:
    """Decode ``source`` with GDI+, scale proportionally to <= max_width, save JPEG."""
    _ensure_gdiplus()
    dll = _GDI
    bitmap = ctypes.c_void_p()
    scaled = ctypes.c_void_p()
    graphics = ctypes.c_void_p()
    status = dll.GdipCreateBitmapFromFile(str(source), ctypes.byref(bitmap))
    if status != 0 or not bitmap.value:
        raise OSError("cannot decode JPEG (%s)" % status)
    try:
        width = ctypes.c_uint32()
        height = ctypes.c_uint32()
        if dll.GdipGetImageWidth(bitmap, ctypes.byref(width)) != 0 or \
           dll.GdipGetImageHeight(bitmap, ctypes.byref(height)) != 0:
            raise OSError("cannot read JPEG dimensions")
        w, h = int(width.value), int(height.value)
        if w <= 0 or h <= 0:
            raise OSError("invalid JPEG dimensions")
        target_w = min(w, max_width)
        target_h = max(1, (h * target_w + w // 2) // w)
        status = dll.GdipCreateBitmapFromScan0(target_w, target_h, 0, 0x26200A, None,
                                               ctypes.byref(scaled))
        if status != 0 or not scaled.value:
            raise OSError("cannot allocate scaled bitmap (%s)" % status)
        status = dll.GdipGetImageGraphicsContext(scaled, ctypes.byref(graphics))
        if status != 0 or not graphics.value:
            raise OSError("cannot create graphics context (%s)" % status)
        if dll.GdipSetInterpolationMode(graphics, 7) != 0:  # HighQualityBicubic
            raise OSError("cannot set interpolation")
        status = dll.GdipDrawImageRectI(graphics, bitmap, 0, 0, target_w, target_h)
        if status != 0:
            raise OSError("GdipDrawImageRectI failed (%s)" % status)
        _save_jpeg(scaled, destination, quality)
        return target_w, target_h
    finally:
        if graphics.value:
            dll.GdipDeleteGraphics(graphics)
        if scaled.value:
            dll.GdipDisposeImage(scaled)
        if bitmap.value:
            dll.GdipDisposeImage(bitmap)


def resize_jpeg_bytes(data: bytes, max_width: int = MAX_WIDTH,
                      quality: int = JPEG_QUALITY) -> bytes:
    """Resize JPEG bytes through temporary files; raises on decode/encode failure."""
    with tempfile.TemporaryDirectory(prefix="lb-cover-opt-") as folder:
        folder = Path(folder)
        source = folder / "in.jpg"
        destination = folder / "out.jpg"
        source.write_bytes(data)
        resize_jpeg_file(source, destination, max_width, quality)
        return destination.read_bytes()


def optimize_download_bytes(data: bytes) -> bytes:
    """New-download hook: normal covers stay byte-identical; wide JPEGs shrink.

    Any decode/encode failure falls back to the original bytes so a cover is
    never lost because the optional thumbnail optimization failed.
    """
    try:
        dims = jpeg_dimensions(data)
        if not dims or dims[0] <= MAX_WIDTH:
            return data
        return resize_jpeg_bytes(data)
    except Exception:
        return data


def store_cover_download(path: Path, data: bytes) -> None:
    """Optimize (when needed) and atomically publish a freshly downloaded cover."""
    atomic_write_bytes(path, optimize_download_bytes(data))


# ---------------- old-library migration ----------------

def migrate_covers(covers_dir: Path, *, dry_run: bool = False,
                   workers: int = WORKERS) -> dict:
    """Resize wide covers in place; safe to rerun and to interrupt."""
    covers_dir = Path(covers_dir)
    result = {
        "dry_run": bool(dry_run), "scanned": 0, "resized": 0, "would_resize": 0,
        "kept": 0, "invalid": 0, "failed": 0, "ignored": 0,
        "bytes_before": 0, "bytes_after": 0, "saved": 0, "errors": [],
    }
    if not covers_dir.is_dir():
        return result
    try:
        names = sorted(entry.name for entry in os.scandir(covers_dir)
                       if entry.is_file(follow_symlinks=False))
    except OSError as exc:
        result["errors"].append(str(exc))
        return result
    targets = []
    for name in names:
        if not _COVER_NAME.fullmatch(name):
            result["ignored"] += 1
            continue
        targets.append(covers_dir / name)

    def one(path: Path):
        try:
            before = path.stat().st_size
            dims = jpeg_dimensions_file(path)
            if dims is None:
                return ("invalid", before, before, None)
            width = dims[0]
            if width <= RESIZE_ABOVE:
                return ("kept", before, before, None)
            if dry_run:
                return ("would_resize", before, before, None)
            temporary = _unused_temp(path.parent)
            try:
                new_w, new_h = resize_jpeg_file(path, temporary)
                if not temporary.is_file() or temporary.stat().st_size == 0:
                    raise OSError("resized cover is empty")
                out_dims = jpeg_dimensions_file(temporary)
                if out_dims != (new_w, new_h) or new_w > MAX_WIDTH:
                    raise OSError("resized cover dimensions mismatch")
                with temporary.open("rb+") as stream:
                    os.fsync(stream.fileno())
                _replace_retry(temporary, path)
                after = path.stat().st_size
                return ("resized", before, after, None)
            finally:
                temporary.unlink(missing_ok=True)
        except Exception as exc:
            return ("failed", 0, 0, "%s: %s" % (path.name, exc))

    if workers > 1 and len(targets) > 1 and not dry_run:
        with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
            outcomes = list(pool.map(one, targets))
    else:
        outcomes = [one(path) for path in targets]
    for outcome, before, after, error in outcomes:
        result["scanned"] += 1
        if outcome == "resized":
            result["resized"] += 1
            result["bytes_before"] += before
            result["bytes_after"] += after
            result["saved"] += max(0, before - after)
        elif outcome == "would_resize":
            result["would_resize"] += 1
            result["bytes_before"] += before
        elif outcome == "kept":
            result["kept"] += 1
        elif outcome == "invalid":
            result["invalid"] += 1
        else:
            result["failed"] += 1
            if error and len(result["errors"]) < 10:
                result["errors"].append(error)
    return result


def format_summary(stats: dict) -> str:
    if stats["dry_run"]:
        return ("封面优化（试运行）: 扫描 {scanned}，将缩放 {would_resize}，保持 {kept}，"
                "损坏保留 {invalid}，失败 {failed}，忽略 {ignored}").format(**stats)
    return ("封面优化: 扫描 {scanned}，缩放 {resized}（{saved} 字节 ≈ {mib:.1f} MiB），"
            "保持 {kept}，损坏保留 {invalid}，失败 {failed}，忽略 {ignored}").format(
        mib=stats["saved"] / (1024 * 1024), **stats)


def select_engine(argv: list[str]) -> list[str]:
    """Route through the Rust builder when the active engine provides it."""
    mode = os.environ.get("LOCALBOX_ENGINE", "auto")
    if mode == "python":
        return [sys.executable, "-B", str(Path(__file__).resolve())] + argv
    root = Path(__file__).resolve().parent
    tool = root / "rust" / "bin" / ("lb-build.exe" if os.name == "nt" else "lb-build")
    if mode == "rust" and not tool.is_file():
        raise SystemExit("缺少 Rust 构建工具，请运行 rust/build.ps1")
    if tool.is_file():
        import subprocess
        try:
            probe = subprocess.run([str(tool), "--help"], capture_output=True,
                                   timeout=10, text=True, encoding="utf-8", errors="replace")
            supported = "--resize-covers" in (probe.stdout or "")
        except Exception:
            supported = False
        if supported:
            return [str(tool), "--resize-covers"] + argv
        if mode == "rust":
            raise SystemExit("Rust 构建工具不支持封面优化，请运行 rust/build.ps1")
    return [sys.executable, "-B", str(Path(__file__).resolve())] + argv


def main(argv: list[str] | None = None) -> int:
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    # Internal marker avoids re-dispatching after engine selection.
    internal = os.environ.get("_COVER_OPTIMIZE_INTERNAL") == "1"
    if not internal and "--help" not in raw_argv and "-h" not in raw_argv:
        cmd = select_engine(raw_argv)
        if cmd[0] != sys.executable:
            import subprocess
            env = dict(os.environ, _COVER_OPTIMIZE_INTERNAL="1")
            return subprocess.call(cmd, env=env)
    parser = argparse.ArgumentParser(description="把旧库中宽度超过 480px 的 JPEG 封面等比缩到最大宽 360px")
    parser.add_argument("--dry-run", action="store_true", help="只统计，不写任何封面")
    parser.add_argument("--workers", type=int, default=WORKERS, help="并发数（默认 4）")
    parser.add_argument("--covers", type=Path, default=None,
                        help="封面目录（默认按 BRIDGE_HOME/BRIDGE_ACCOUNT_ID 选择当前账号）")
    parser.add_argument("--json", action="store_true", help="输出 JSON 统计")
    args = parser.parse_args(raw_argv)
    if args.covers is not None:
        covers = args.covers
    else:
        from bridge_paths import DATA
        covers = DATA / "covers"
    stats = migrate_covers(covers, dry_run=args.dry_run, workers=max(1, args.workers))
    if args.json:
        import json
        print(json.dumps(stats, ensure_ascii=False))
    else:
        print(format_summary(stats))
        for line in stats.get("errors", []):
            print("  " + line)
    return 0 if stats["failed"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
