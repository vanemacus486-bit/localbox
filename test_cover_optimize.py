"""Synthetic tests for cover thumbnail optimization and old-library migration.

All images are generated in temporary directories with Windows GDI+ (the same
decoder/encoder the production code uses), so no real library is touched.
"""
from __future__ import annotations

import ctypes
import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import cover_optimize as co

ROOT = Path(__file__).resolve().parent
WINDOWS = os.name == "nt"


def _make_jpeg(path: Path, width: int, height: int) -> None:
    """Write a synthetic solid-colour JPEG with GDI+."""
    co._ensure_gdiplus()
    dll = co._GDI
    pixels = (ctypes.c_ubyte * (width * height * 4)).from_buffer_copy(
        b"\xff\xc0\x80\x20" * (width * height)
    )
    bitmap = ctypes.c_void_p()
    status = dll.GdipCreateBitmapFromScan0(
        width, height, width * 4, 0x26200A, ctypes.byref(pixels), ctypes.byref(bitmap)
    )
    if status != 0 or not bitmap.value:
        raise OSError("test bitmap allocation failed (%s)" % status)
    try:
        co._save_jpeg(bitmap, path, 82)
    finally:
        dll.GdipDisposeImage(bitmap)


def _scratch(name: str) -> Path:
    folder = Path(tempfile.mkdtemp(prefix="lb-cover-test-%s-" % name))
    return folder


class JpegHeaderTests(unittest.TestCase):
    def test_dimensions_parser_and_damage(self):
        sample = bytes([
            0xFF, 0xD8,
            0xFF, 0xE0, 0x00, 0x04, 0x00, 0x00,
            0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x00, 0x20, 0x00, 0x40, 0x01, 0x01, 0x11,
            0x00,
        ])
        self.assertEqual(co.jpeg_dimensions(sample), (64, 32))
        self.assertIsNone(co.jpeg_dimensions(b"not a jpeg"))
        self.assertIsNone(co.jpeg_dimensions(b"\xff\xd8\xff\xc0"))


@unittest.skipUnless(WINDOWS, "cover resize uses Windows GDI+")
class DownloadHookTests(unittest.TestCase):
    def setUp(self):
        self.dir = _scratch("download")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))

    def test_only_wide_jpegs_are_resized_and_failures_fall_back(self):
        for width, height, expected_height in ((1000, 600, 216), (400, 300, 270)):
            wide_path = self.dir / f"{width}.jpg"
            _make_jpeg(wide_path, width, height)
            wide = wide_path.read_bytes()
            optimized = co.optimize_download_bytes(wide)
            self.assertEqual(co.jpeg_dimensions(optimized), (360, expected_height))
            if width == 1000:
                self.assertLess(len(optimized), len(wide))

        for width, height in ((323, 430), (360, 320)):
            path = self.dir / ("%d.jpg" % width)
            _make_jpeg(path, width, height)
            original = path.read_bytes()
            self.assertEqual(co.optimize_download_bytes(original), original)

        corrupt = b"not a jpeg at all"
        self.assertEqual(co.optimize_download_bytes(corrupt), corrupt)

        truncated = bytes([
            0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x02, 0x58, 0x03, 0x90,
            0x01, 0x01, 0x11, 0x00, 0xFF, 0xD9,
        ])
        self.assertEqual(co.jpeg_dimensions(truncated), (912, 600))
        self.assertEqual(co.optimize_download_bytes(truncated), truncated)

    def test_atomic_publish_and_preserve_on_write_failure(self):
        path = self.dir / "7.jpg"
        old = b"previous cover bytes"
        path.write_bytes(old)
        wide_path = self.dir / "source.jpg"
        _make_jpeg(wide_path, 1000, 600)

        with mock.patch.object(co, "_replace_retry", side_effect=PermissionError("busy")):
            with self.assertRaises(PermissionError):
                co.store_cover_download(path, wide_path.read_bytes())
        self.assertEqual(path.read_bytes(), old)
        leftovers = [p.name for p in self.dir.iterdir() if ".tmp" in p.name]
        self.assertEqual(leftovers, [])

        co.store_cover_download(path, wide_path.read_bytes())
        self.assertEqual(co.jpeg_dimensions_file(path), (360, 216))
        self.assertEqual([p.name for p in self.dir.iterdir() if ".tmp" in p.name], [])

        path.write_bytes(b"old")
        co.store_cover_download(path, b"damaged download")
        self.assertEqual(path.read_bytes(), b"damaged download")


@unittest.skipUnless(WINDOWS, "cover resize uses Windows GDI+")
class MigrationTests(unittest.TestCase):
    def setUp(self):
        self.dir = _scratch("migrate")
        self.addCleanup(lambda: __import__("shutil").rmtree(self.dir, ignore_errors=True))

    def test_policy_threshold_idempotence_and_dry_run(self):
        fixtures = {
            "1001.jpg": (1000, 600),
            "1002.jpg": (481, 300),
            "1003.jpg": (480, 320),
            "1004.jpg": (460, 300),
            "1005.jpg": (360, 240),
        }
        originals = {}
        for name, (width, height) in fixtures.items():
            path = self.dir / name
            _make_jpeg(path, width, height)
            originals[name] = path.read_bytes()
        corrupt = self.dir / "1006.jpg"
        corrupt.write_bytes(b"damaged cover bytes")
        originals[corrupt.name] = corrupt.read_bytes()
        notes = self.dir / "notes.jpg"
        notes.write_bytes(b"ignored")
        temp_like = self.dir / ".cover-opt.123.tmp.jpg"
        temp_like.write_bytes(b"ignored temp")

        dry = co.migrate_covers(self.dir, dry_run=True, workers=2)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["scanned"], 6)
        self.assertEqual(dry["would_resize"], 2)
        self.assertEqual(dry["kept"], 3)
        self.assertEqual(dry["invalid"], 1)
        self.assertEqual(dry["ignored"], 2)
        self.assertEqual(dry["resized"], 0)
        for name, original in originals.items():
            self.assertEqual((self.dir / name).read_bytes(), original)

        applied = co.migrate_covers(self.dir, workers=2)
        self.assertEqual(applied["scanned"], 6)
        self.assertEqual(applied["resized"], 2, applied["errors"])
        self.assertEqual(applied["kept"], 3)
        self.assertEqual(applied["invalid"], 1)
        self.assertEqual(applied["failed"], 0, applied["errors"])
        self.assertGreater(applied["saved"], 0)
        self.assertEqual(co.jpeg_dimensions_file(self.dir / "1001.jpg"), (360, 216))
        self.assertEqual(co.jpeg_dimensions_file(self.dir / "1002.jpg"), (360, 225))
        for name in ("1003.jpg", "1004.jpg", "1005.jpg", "1006.jpg"):
            self.assertEqual((self.dir / name).read_bytes(), originals[name])
        self.assertEqual(notes.read_bytes(), b"ignored")
        self.assertEqual(temp_like.read_bytes(), b"ignored temp")

        again = co.migrate_covers(self.dir, workers=2)
        self.assertEqual(again["resized"], 0)
        self.assertEqual(again["kept"], 5)
        self.assertEqual(again["invalid"], 1)
        self.assertEqual(again["failed"], 0)

    def test_truncated_wide_jpeg_fails_and_original_is_kept(self):
        truncated = bytes([
            0xFF, 0xD8, 0xFF, 0xC0, 0x00, 0x0B, 0x08, 0x02, 0x58, 0x03, 0xE8,
            0x01, 0x01, 0x11, 0x00, 0xFF, 0xD9, 0x00, 0x01,
        ])
        path = self.dir / "2001.jpg"
        path.write_bytes(truncated)
        self.assertEqual(co.jpeg_dimensions(truncated), (1000, 600))
        stats = co.migrate_covers(self.dir, workers=1)
        self.assertEqual(stats["scanned"], 1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["resized"], 0)
        self.assertEqual(path.read_bytes(), truncated)
        self.assertEqual([p.name for p in self.dir.iterdir() if ".tmp" in p.name], [])

    def test_failed_replace_keeps_original_and_cleans_temp(self):
        path = self.dir / "3001.jpg"
        _make_jpeg(path, 1000, 600)
        original = path.read_bytes()
        with mock.patch.object(co, "_replace_retry", side_effect=PermissionError("busy")):
            stats = co.migrate_covers(self.dir, workers=1)
        self.assertEqual(stats["failed"], 1)
        self.assertEqual(stats["resized"], 0)
        self.assertTrue(stats["errors"])
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual([p.name for p in self.dir.iterdir() if ".tmp" in p.name], [])

    def test_reader_sees_old_file_until_atomic_replace(self):
        path = self.dir / "4001.jpg"
        _make_jpeg(path, 1000, 600)
        original = path.read_bytes()
        ready = threading.Event()
        release = threading.Event()
        real_resize = co.resize_jpeg_file

        def delayed_resize(source, destination, *args, **kwargs):
            result = real_resize(source, destination, *args, **kwargs)
            ready.set()
            release.wait(5)
            return result

        box = {}

        def run():
            box["stats"] = co.migrate_covers(self.dir, workers=1)

        with mock.patch.object(co, "resize_jpeg_file", side_effect=delayed_resize):
            thread = threading.Thread(target=run)
            thread.start()
            try:
                self.assertTrue(ready.wait(5), "resize did not reach temp-write stage")
                # The new thumbnail exists only as a temp file; the target is intact.
                self.assertEqual(path.read_bytes(), original)
                self.assertTrue(any(".tmp" in p.name for p in self.dir.iterdir()))
            finally:
                release.set()
                thread.join(10)
        self.assertFalse(thread.is_alive())
        self.assertEqual(box["stats"]["resized"], 1, box["stats"]["errors"])
        self.assertEqual(co.jpeg_dimensions_file(path), (360, 216))
        self.assertEqual([p.name for p in self.dir.iterdir() if ".tmp" in p.name], [])


class EntryPointTests(unittest.TestCase):
    def test_engine_selection_respects_mode_and_old_binary(self):
        with tempfile.TemporaryDirectory() as tmp:
            fake_file = Path(tmp) / "cover_optimize.py"
            with mock.patch.object(co, "__file__", str(fake_file)):
                with mock.patch.dict(os.environ, {"LOCALBOX_ENGINE": "python"}):
                    cmd = co.select_engine(["--dry-run", "--json"])
                    self.assertEqual(cmd[0], sys.executable)
                    self.assertEqual(cmd[-2:], ["--dry-run", "--json"])
                with mock.patch.dict(os.environ, {"LOCALBOX_ENGINE": "auto"}):
                    cmd = co.select_engine(["--dry-run"])
                    self.assertEqual(cmd[0], sys.executable)
                with mock.patch.dict(os.environ, {"LOCALBOX_ENGINE": "rust"}):
                    with self.assertRaises(SystemExit):
                        co.select_engine(["--dry-run"])
            tool = Path(tmp) / "rust" / "bin" / ("lb-build.exe" if os.name == "nt" else "lb-build")
            tool.parent.mkdir(parents=True)
            tool.write_bytes(b"")
            with mock.patch.object(co, "__file__", str(fake_file)):
                with mock.patch.dict(os.environ, {"LOCALBOX_ENGINE": "rust"}), \
                     mock.patch("subprocess.run", return_value=SimpleNamespace(stdout="--resize-covers")):
                    cmd = co.select_engine(["--dry-run", "--json"])
                    self.assertEqual(cmd[0], str(tool))
                    self.assertEqual(cmd[1:], ["--resize-covers", "--dry-run", "--json"])
                with mock.patch.dict(os.environ, {"LOCALBOX_ENGINE": "auto"}), \
                     mock.patch("subprocess.run", return_value=SimpleNamespace(stdout="--help only")):
                    cmd = co.select_engine(["--dry-run"])
                    self.assertEqual(cmd[0], sys.executable)
                with mock.patch.dict(os.environ, {"LOCALBOX_ENGINE": "rust"}), \
                     mock.patch("subprocess.run", return_value=SimpleNamespace(stdout="--help only")):
                    with self.assertRaises(SystemExit):
                        co.select_engine(["--dry-run"])

    @unittest.skipUnless(WINDOWS, "cover resize uses Windows GDI+")
    def test_cli_account_scope_and_media_untouched(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            account = "a" * 32
            data = home / "accounts" / account / "douyin_data"
            covers = data / "covers"
            covers.mkdir(parents=True)
            media = data / "media" / "keep.mp4"
            media.parent.mkdir(parents=True)
            media.write_bytes(b"original playback media")
            wide = covers / "9001.jpg"
            _make_jpeg(wide, 1000, 600)
            original = wide.read_bytes()

            env = dict(os.environ, BRIDGE_HOME=str(home), BRIDGE_ACCOUNT_ID=account,
                       LOCALBOX_ENGINE="python", PYTHONUTF8="1")
            command = [sys.executable, "-B", str(ROOT / "cover_optimize.py")]
            dry = subprocess.run(command + ["--dry-run", "--json"], cwd=ROOT, env=env,
                                 capture_output=True, timeout=60)
            self.assertEqual(dry.returncode, 0, dry.stderr.decode("utf-8", "replace"))
            stats = json.loads(dry.stdout.decode("utf-8"))
            self.assertTrue(stats["dry_run"])
            self.assertEqual(stats["scanned"], 1)
            self.assertEqual(stats["would_resize"], 1)
            self.assertEqual(wide.read_bytes(), original)

            done = subprocess.run(command + ["--json"], cwd=ROOT, env=env,
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            stats = json.loads(done.stdout.decode("utf-8"))
            self.assertEqual(stats["resized"], 1)
            self.assertEqual(co.jpeg_dimensions_file(wide), (360, 216))
            self.assertEqual(media.read_bytes(), b"original playback media")

            # Explicit --covers is independent from the account home.
            explicit = home / "elsewhere"
            explicit.mkdir()
            _make_jpeg(explicit / "1.jpg", 1000, 600)
            done = subprocess.run(command + ["--covers", str(explicit), "--dry-run", "--json"],
                                  cwd=ROOT, env=dict(env, BRIDGE_ACCOUNT_ID="legacy"),
                                  capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            stats = json.loads(done.stdout.decode("utf-8"))
            self.assertEqual(stats["would_resize"], 1)

    @unittest.skipUnless(WINDOWS, "cover resize uses Windows GDI+")
    def test_installed_rust_entry_matches_python(self):
        tool = ROOT / "rust" / "bin" / ("lb-build.exe" if os.name == "nt" else "lb-build")
        if not tool.is_file():
            self.skipTest("Rust builder not built")
        probe = subprocess.run([str(tool), "--help"], capture_output=True, timeout=10)
        if b"--resize-covers" not in probe.stdout:
            self.skipTest("installed Rust builder predates cover migration")
        with tempfile.TemporaryDirectory() as tmp:
            covers = Path(tmp)
            wide = covers / "5001.jpg"
            small = covers / "5002.jpg"
            _make_jpeg(wide, 1000, 600)
            _make_jpeg(small, 400, 300)
            small_bytes = small.read_bytes()
            env = dict(os.environ, LOCALBOX_ENGINE="rust", PYTHONUTF8="1")
            command = [sys.executable, "-B", str(ROOT / "cover_optimize.py")]
            dry = subprocess.run(command + ["--covers", str(covers), "--dry-run", "--json"],
                                 cwd=ROOT, env=env, capture_output=True, timeout=60)
            self.assertEqual(dry.returncode, 0, dry.stderr.decode("utf-8", "replace"))
            self.assertEqual(json.loads(dry.stdout.decode("utf-8"))["would_resize"], 1)
            done = subprocess.run(command + ["--covers", str(covers), "--json"],
                                  cwd=ROOT, env=env, capture_output=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr.decode("utf-8", "replace"))
            stats = json.loads(done.stdout.decode("utf-8"))
            self.assertEqual(stats["resized"], 1, stats)
            self.assertEqual(stats["kept"], 1)
            self.assertEqual(co.jpeg_dimensions_file(wide), (360, 216))
            self.assertEqual(small.read_bytes(), small_bytes)
            again = subprocess.run(command + ["--covers", str(covers), "--json"],
                                   cwd=ROOT, env=env, capture_output=True, timeout=60)
            self.assertEqual(again.returncode, 0, again.stderr.decode("utf-8", "replace"))
            self.assertEqual(json.loads(again.stdout.decode("utf-8"))["resized"], 0)


if __name__ == "__main__":
    unittest.main()
