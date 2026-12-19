"""同步历史自动管理：最近几次保留未压缩，更早已完成的无损压缩归档。

只处理两个同步产物目录：
  * douyin_data/like_http_runs/
  * douyin_data/account-sync-runs/

规则（保守）：
  * 每个目录按名字倒序保留最近 keep（默认 3）个运行目录，未压缩。
  * 被当前 checkpoint / account-sync.json 引用的运行、以及所有未完成或
    缺少明确完成证据的运行，一律不归档。
  * 已完成且可归档的运行打成确定性 tar.gz 到
    douyin_data/run-archives/<category>/<run>.tar.gz；先落临时文件，逐文件
    校验大小与 SHA-256 一致并 fsync 后再原子替换；确认归档可靠后才把原目录
    改名进回收目录并删除。中断只会留下临时文件/回收目录，不丢原数据。
  * 同一 DATA 目录用 OS 文件锁 + 进程内线程锁串行化，多个进程同时跑也安全。
  * 重复运行幂等；已有归档但源目录还在时会先校验，匹配才回收源目录，不匹配
    则从源目录重建并替换。

CLI：
  venv\\Scripts\\python.exe sync_history.py --preview
  venv\\Scripts\\python.exe sync_history.py --apply
  venv\\Scripts\\python.exe sync_history.py --verify-all
  venv\\Scripts\\python.exe sync_history.py --restore like_http_runs/<name> --dest <dir>
"""
from __future__ import annotations

import argparse
import contextlib
import gzip
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import sys
import tarfile
import threading
import time
import uuid

DEFAULT_KEEP = 3
CATEGORIES = ('like_http_runs', 'account-sync-runs')
ARCHIVE_DIR_NAME = 'run-archives'
MARKER_NAME = '.run-complete.json'
TRASH_PREFIX = '.recycling-'
DEFAULT_COMPRESSLEVEL = 6
SAMPLE_RATIO_FALLBACK = 0.19
CHUNK = 1024 * 1024


class ArchiveError(RuntimeError):
    pass


class ArchiveBusy(RuntimeError):
    pass


# ---------------------------------------------------------------- locking

_process_locks = {}
_process_locks_guard = threading.Lock()


def _thread_lock(key):
    with _process_locks_guard:
        return _process_locks.setdefault(key, threading.Lock())


def _lock_file_path(data_dir):
    return Path(data_dir).parent / '.bridge-run-archive.lock'


@contextlib.contextmanager
def archive_lock(data_dir, timeout=0):
    """Process-safe exclusive lock. Raises ArchiveBusy instead of blocking forever."""
    data_dir = Path(data_dir)
    lock_key = str(_lock_file_path(data_dir).resolve())
    deadline = time.monotonic() + max(0.0, float(timeout))
    tlock = _thread_lock(lock_key)
    if timeout > 0:
        got_thread = tlock.acquire(timeout=timeout)
    else:
        got_thread = tlock.acquire(blocking=False)
    if not got_thread:
        raise ArchiveBusy('另一个历史归档任务正在运行')
    raw = None
    try:
        path = _lock_file_path(data_dir)
        path.parent.mkdir(parents=True, exist_ok=True)
        while True:
            raw = path.open('a+b')
            raw.seek(0, 2)
            if not raw.tell():
                raw.write(b'0')
                raw.flush()
            raw.seek(0)
            try:
                if os.name == 'nt':
                    import msvcrt
                    msvcrt.locking(raw.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(raw, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                raw.close()
                raw = None
                if time.monotonic() >= deadline:
                    raise ArchiveBusy('另一个历史归档任务正在运行')
                time.sleep(min(0.05, max(0.0, deadline - time.monotonic())))
        try:
            yield
        finally:
            if raw is not None:
                try:
                    raw.seek(0)
                    if os.name == 'nt':
                        import msvcrt
                        msvcrt.locking(raw.fileno(), msvcrt.LK_UNLCK, 1)
                    else:
                        import fcntl
                        fcntl.flock(raw, fcntl.LOCK_UN)
                finally:
                    raw.close()
                    raw = None
    finally:
        if raw is not None:
            try:
                raw.close()
            except OSError:
                pass
        tlock.release()


# ---------------------------------------------------------------- basic helpers

def _dir_size(path):
    total = 0
    for p in Path(path).rglob('*'):
        try:
            if p.is_file() and not p.is_symlink():
                total += p.stat().st_size
        except OSError:
            pass
    return total


def _read_json(path, fallback=None):
    try:
        return json.loads(Path(path).read_text(encoding='utf-8'))
    except Exception:
        return fallback


def _safe_run_names(runs_dir, exclude_prefix=('.')):
    if not runs_dir.exists():
        return []
    names = [p.name for p in runs_dir.iterdir()
             if p.is_dir() and not any(p.name.startswith(x) for x in exclude_prefix)]
    # Account run names are nanosecond numbers; like_http runs are timestamps
    # (optionally inc_-prefixed). Normalize to the numeric time part so an
    # inc_* name never sorts above a newer timestamp directory.
    def sort_key(name):
        base = name[4:] if name.startswith('inc_') else name
        digits = re.sub(r'\D', '', base)
        return (int(digits) if digits else -1, name)
    return sorted(names, key=sort_key, reverse=True)


def _archive_path(data_dir, category, name):
    return Path(data_dir) / ARCHIVE_DIR_NAME / category / (name + '.tar.gz')


# ---------------------------------------------------------------- completion evidence

_LIKE_PAGE_RE = re.compile(r'^s(\d+)_.*_(\d+)\.json$')


def _like_completion(path):
    """Return (complete, reason). Conservative: missing evidence -> incomplete."""
    path = Path(path)
    marker = path / MARKER_NAME
    if marker.exists():
        data = _read_json(marker)
        if isinstance(data, dict) and data.get('complete') is True:
            return True, 'completion_marker'
        return False, 'invalid_completion_marker'
    if path.name.startswith('inc_'):
        # Legacy incremental intermediates have no end marker and no has_more flag.
        return False, 'legacy_incremental_without_completion_marker'
    pages = []
    for f in path.iterdir():
        if not f.is_file():
            continue
        m = _LIKE_PAGE_RE.match(f.name)
        if m:
            pages.append((int(m.group(1)), int(m.group(2)), f))
    if not pages:
        return False, 'no_page_files'
    pages.sort(key=lambda x: (x[0], x[1]))
    numbers = [x[0] for x in pages]
    if len(set(numbers)) != len(numbers) or numbers != list(range(1, len(numbers) + 1)):
        return False, 'page_sequence_not_contiguous'
    last = _read_json(pages[-1][2])
    if not isinstance(last, dict):
        return False, 'last_page_unreadable'
    status = last.get('status_code')
    if status not in (0, None):
        return False, 'last_page_bad_status'
    more = last.get('has_more')
    if more not in (0, False):
        return False, 'last_page_has_more'
    return True, 'final_page_has_more_false'


def _account_completion(path):
    """Return (complete, reason). A run must have both favorite/like positions complete
    and all committed page files present (legacy replay reads those pages on resume)."""
    path = Path(path)
    marker = path / MARKER_NAME
    if marker.exists():
        data = _read_json(marker)
        if not (isinstance(data, dict) and data.get('complete') is True):
            return False, 'invalid_completion_marker'
    for kind in ('favorites', 'likes'):
        pos = _read_json(path / (kind + '-position.json'))
        if not isinstance(pos, dict):
            return False, 'missing_or_invalid_%s_position' % kind
        if pos.get('complete') is not True:
            return False, '%s_incomplete' % kind
        pages = pos.get('pages')
        if type(pages) is not int or pages < 1:
            return False, '%s_invalid_pages' % kind
        folder = path / kind
        for no in range(1, pages + 1):
            if not (folder / ('%06d.json' % no)).is_file():
                return False, '%s_missing_page_%d' % (kind, no)
    return True, 'both_positions_complete'


def _protected_names(data_dir, category):
    """Runs referenced by a resume/read path, or an in-progress task state."""
    protected = set()
    data_dir = Path(data_dir)
    if category == 'like_http_runs':
        cp = _read_json(data_dir / 'like_http_checkpoint.json', {})
        if isinstance(cp, dict) and cp.get('run_dir'):
            try:
                run_dir = Path(cp['run_dir'])
                if run_dir.parent.resolve() == (data_dir / category).resolve():
                    protected.add(run_dir.name)
            except (OSError, ValueError):
                pass
    elif category == 'account-sync-runs':
        state = _read_json(data_dir / 'account-sync.json', {})
        if isinstance(state, dict):
            run = state.get('run')
            if isinstance(run, str) and run:
                protected.add(run)
    return protected


def _completion(category, path):
    return _like_completion(path) if category == 'like_http_runs' else _account_completion(path)


# ---------------------------------------------------------------- preview classification

def _classify_category(data_dir, category, keep):
    runs_dir = Path(data_dir) / category
    names = _safe_run_names(runs_dir)
    keep_names = set(names[:max(0, int(keep))])
    protected = _protected_names(data_dir, category)
    items = []
    for name in names:
        path = runs_dir / name
        size = _dir_size(path)
        if name in protected:
            status, reason = 'keep_protected', 'referenced_by_resume_or_current_state'
        elif name in keep_names:
            status, reason = 'keep_recent', 'recent_%d' % keep
        else:
            complete, reason = _completion(category, path)
            status = 'archive' if complete else 'keep_incomplete'
        items.append({
            'category': category,
            'name': name,
            'path': str(path),
            'size': size,
            'status': status,
            'reason': reason,
            'archive': str(_archive_path(data_dir, category, name)),
            'archive_exists': _archive_path(data_dir, category, name).is_file(),
        })
    return items


def _sample_files(items, budget=6 * 1024 * 1024):
    picked = []
    for item in items:
        if item['status'] != 'archive':
            continue
        root = Path(item['path'])
        files = sorted(p for p in root.rglob('*') if p.is_file() and not p.is_symlink())
        if not files:
            continue
        indexes = sorted({0, len(files) // 2, len(files) - 1})
        for i in indexes:
            picked.append(files[i])
            if len(picked) >= 9:
                return picked
    return picked


def _estimate_ratio(items):
    files = _sample_files(items)
    raw = 0
    comp = 0
    for p in files:
        try:
            data = p.read_bytes()[:2 * 1024 * 1024]
            if not data:
                continue
            raw += len(data)
            comp += len(gzip.compress(data, compresslevel=DEFAULT_COMPRESSLEVEL, mtime=0))
        except OSError:
            continue
    if raw < 4096:
        return SAMPLE_RATIO_FALLBACK, raw
    return min(1.0, comp / raw), raw


def preview(data_dir, *, keep=DEFAULT_KEEP, categories=CATEGORIES):
    data_dir = Path(data_dir)
    report = {
        'mode': 'preview',
        'data': str(data_dir),
        'keep': keep,
        'categories': {},
        'runs': [],
        'source_bytes': 0,
        'eligible_count': 0,
        'eligible_bytes': 0,
        'kept_bytes': 0,
        'estimated_ratio': SAMPLE_RATIO_FALLBACK,
        'sample_bytes': 0,
        'estimated_savings_bytes': 0,
    }
    all_items = []
    for category in categories:
        items = _classify_category(data_dir, category, keep)
        all_items.extend(items)
        report['categories'][category] = items
    ratio, sample_bytes = _estimate_ratio(all_items)
    if ratio is None:
        ratio = SAMPLE_RATIO_FALLBACK
    report['estimated_ratio'] = ratio
    report['sample_bytes'] = sample_bytes
    for item in all_items:
        report['runs'].append({k: item[k] for k in
                               ('category', 'name', 'size', 'status', 'reason', 'archive', 'archive_exists')})
        report['source_bytes'] += item['size']
        if item['status'] == 'archive':
            report['eligible_count'] += 1
            report['eligible_bytes'] += item['size']
        else:
            report['kept_bytes'] += item['size']
    report['estimated_savings_bytes'] = int(report['eligible_bytes'] * (1.0 - ratio))
    return report


# ---------------------------------------------------------------- archive build / verify / restore

def _tar_info(name, *, is_dir=False, size=0):
    ti = tarfile.TarInfo(name)
    ti.type = tarfile.DIRTYPE if is_dir else tarfile.REGTYPE
    ti.mode = 0o755 if is_dir else 0o644
    ti.mtime = 0
    ti.uid = 0
    ti.gid = 0
    ti.uname = ''
    ti.gname = ''
    ti.size = 0 if is_dir else size
    return ti


def build_archive(source_dir, target, *, compresslevel=DEFAULT_COMPRESSLEVEL):
    """Write deterministic tar.gz containing source_dir under its own name."""
    source_dir = Path(source_dir)
    target = Path(target)
    if not source_dir.is_dir():
        raise ArchiveError('source directory missing: %s' % source_dir)
    root = source_dir.name
    entries = sorted(source_dir.rglob('*'), key=lambda p: p.relative_to(source_dir).as_posix())
    for p in entries:
        if p.is_symlink():
            raise ArchiveError('refusing symlink in run directory: %s' % p)
    with target.open('wb') as raw:
        gz = gzip.GzipFile(fileobj=raw, mode='wb', compresslevel=compresslevel,
                           mtime=0, filename='')
        try:
            with tarfile.open(fileobj=gz, mode='w|', format=tarfile.PAX_FORMAT) as tar:
                tar.addfile(_tar_info(root + '/', is_dir=True))
                for p in entries:
                    rel = p.relative_to(source_dir).as_posix()
                    arcname = root + '/' + rel
                    if p.is_dir():
                        tar.addfile(_tar_info(arcname + '/', is_dir=True))
                    elif p.is_file():
                        st = p.stat()
                        with p.open('rb') as fh:
                            tar.addfile(_tar_info(arcname, size=st.st_size), fh)
                    else:
                        raise ArchiveError('unsupported entry in run directory: %s' % p)
        finally:
            gz.close()
        raw.flush()
        os.fsync(raw.fileno())


def _member_rel(member_name, root):
    name = member_name.rstrip('/')
    if name.startswith('/') or '\\' in name:
        raise ArchiveError('unsafe archive member: %s' % member_name)
    parts = PurePosixPath(name).parts
    if not parts or '..' in parts or parts[0] != root:
        raise ArchiveError('unsafe archive member: %s' % member_name)
    return '/'.join(parts[1:])


def _sha256_file(path):
    h = hashlib.sha256()
    size = 0
    with Path(path).open('rb') as fh:
        while True:
            chunk = fh.read(CHUNK)
            if not chunk:
                break
            size += len(chunk)
            h.update(chunk)
    return size, h.hexdigest()


def verify_archive(archive, source_dir=None, *, expected_root=None):
    """Verify a tar.gz can be fully read. If source_dir is given, compare every
    relative path, file size and SHA-256 against source_dir byte-for-byte."""
    archive = Path(archive)
    if expected_root is None:
        if archive.name.endswith('.tar.gz'):
            expected_root = archive.name[:-7]
        elif source_dir is not None:
            expected_root = Path(source_dir).name
        else:
            raise ArchiveError('cannot determine archive root name')
    if not archive.is_file():
        raise ArchiveError('archive missing: %s' % archive)
    files = {}
    dirs = set()
    try:
        with tarfile.open(archive, mode='r:gz') as tar:
            for member in tar:
                rel = _member_rel(member.name, expected_root)
                if member.isdir():
                    if rel:
                        if rel in dirs:
                            raise ArchiveError('duplicate directory in archive: %s' % rel)
                        dirs.add(rel)
                    continue
                if not member.isfile():
                    raise ArchiveError('unsupported archive member: %s' % member.name)
                if rel in files:
                    raise ArchiveError('duplicate file in archive: %s' % rel)
                if member.size < 0:
                    raise ArchiveError('invalid member size: %s' % rel)
                fh = tar.extractfile(member)
                if fh is None:
                    raise ArchiveError('unreadable archive member: %s' % rel)
                h = hashlib.sha256()
                size = 0
                while True:
                    chunk = fh.read(CHUNK)
                    if not chunk:
                        break
                    size += len(chunk)
                    h.update(chunk)
                if size != member.size:
                    raise ArchiveError('truncated archive member: %s' % rel)
                files[rel] = (size, h.hexdigest())
    except ArchiveError:
        raise
    except Exception as e:
        raise ArchiveError('archive unreadable: %s (%s)' % (archive, e)) from e

    manifest = {
        'name': expected_root,
        'files': {k: {'size': v[0], 'sha256': v[1]} for k, v in sorted(files.items())},
        'dirs': sorted(dirs),
    }
    if source_dir is not None:
        source_dir = Path(source_dir)
        if not source_dir.is_dir():
            raise ArchiveError('source directory missing: %s' % source_dir)
        expected_files = {}
        expected_dirs = set()
        for p in source_dir.rglob('*'):
            rel = p.relative_to(source_dir).as_posix()
            if p.is_symlink():
                raise ArchiveError('refusing symlink in source: %s' % p)
            if p.is_dir():
                expected_dirs.add(rel)
            elif p.is_file():
                expected_files[rel] = p
            else:
                raise ArchiveError('unsupported source entry: %s' % p)
        if set(files) != set(expected_files):
            missing = sorted(set(expected_files) - set(files))
            extra = sorted(set(files) - set(expected_files))
            raise ArchiveError('archive file set mismatch (missing=%s extra=%s)' % (missing[:3], extra[:3]))
        if dirs != expected_dirs:
            raise ArchiveError('archive directory set mismatch')
        for rel, p in sorted(expected_files.items()):
            size, digest = _sha256_file(p)
            if files[rel] != (size, digest):
                raise ArchiveError('archive content mismatch: %s' % rel)
    return manifest


def restore_archive(archive, destination, *, expected_root=None):
    """Safely extract an archive to destination/<run-name>; returns restored path."""
    archive = Path(archive)
    if expected_root is None:
        if archive.name.endswith('.tar.gz'):
            expected_root = archive.name[:-7]
        else:
            raise ArchiveError('cannot determine archive root name')
    destination = Path(destination)
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / expected_root
    if target.exists():
        raise FileExistsError(str(target))
    temp = destination / ('.restore-%s-%s' % (expected_root, uuid.uuid4().hex))
    temp.mkdir()
    try:
        with tarfile.open(archive, mode='r:gz') as tar:
            for member in tar:
                rel = _member_rel(member.name, expected_root)
                if not rel:
                    continue
                out = temp.joinpath(*PurePosixPath(rel).parts)
                resolved = out.resolve()
                if temp.resolve() not in (resolved, *resolved.parents):
                    raise ArchiveError('unsafe extraction path: %s' % member.name)
                if member.isdir():
                    out.mkdir(parents=True, exist_ok=True)
                elif member.isfile():
                    out.parent.mkdir(parents=True, exist_ok=True)
                    fh = tar.extractfile(member)
                    if fh is None:
                        raise ArchiveError('unreadable archive member: %s' % member.name)
                    with out.open('wb') as dst:
                        while True:
                            chunk = fh.read(CHUNK)
                            if not chunk:
                                break
                            dst.write(chunk)
                else:
                    raise ArchiveError('unsupported archive member: %s' % member.name)
        temp.rename(target)
        return target
    finally:
        if temp.exists():
            shutil.rmtree(temp, ignore_errors=True)


# ---------------------------------------------------------------- apply / recycle

def _recycle_source(source, archive):
    source = Path(source)
    trash = source.parent / (TRASH_PREFIX + source.name + '-' + uuid.uuid4().hex)
    os.replace(source, trash)
    shutil.rmtree(trash)
    return trash


def _cleanup_stale_temp(archive_dir):
    if not archive_dir.is_dir():
        return
    for p in archive_dir.iterdir():
        if p.is_file() and p.name.endswith('.tmp') and p.name.startswith('.'):
            try:
                p.unlink()
            except OSError:
                pass


def _cleanup_trash(runs_dir, archive_dir):
    if not runs_dir.is_dir():
        return
    for child in list(runs_dir.iterdir()):
        if not (child.is_dir() and child.name.startswith(TRASH_PREFIX)):
            continue
        rest = child.name[len(TRASH_PREFIX):]
        original, sep, _ = rest.rpartition('-')
        if not sep or not original:
            continue
        final = archive_dir / (original + '.tar.gz')
        if not final.is_file():
            continue
        try:
            verify_archive(final, child, expected_root=original)
        except Exception:
            continue
        try:
            shutil.rmtree(child)
        except OSError:
            pass


def _archive_item(data_dir, item, *, compresslevel):
    source = Path(item['path'])
    final = Path(item['archive'])
    final.parent.mkdir(parents=True, exist_ok=True)
    source_bytes = item['size']
    if final.is_file():
        try:
            verify_archive(final, source)
            _recycle_source(source, final)
            return {
                'category': item['category'], 'name': item['name'],
                'action': 'verified_existing_archive_recycled_source',
                'source_bytes': source_bytes, 'archive_size': final.stat().st_size,
                'archive': str(final),
            }
        except Exception:
            # Existing archive is corrupt/mismatched; regenerate from intact source.
            pass
    temp = final.with_name('.' + final.name + '.' + str(os.getpid()) + '.' + uuid.uuid4().hex + '.tmp')
    try:
        build_archive(source, temp, compresslevel=compresslevel)
        verify_archive(temp, source)
        os.replace(temp, final)
        archive_size = final.stat().st_size
        _recycle_source(source, final)
        return {
            'category': item['category'], 'name': item['name'],
            'action': 'archived_and_recycled_source',
            'source_bytes': source_bytes, 'archive_size': archive_size,
            'archive': str(final),
        }
    finally:
        try:
            temp.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass


def apply(data_dir, *, keep=DEFAULT_KEEP, categories=CATEGORIES,
          lock_timeout=0, compresslevel=DEFAULT_COMPRESSLEVEL):
    data_dir = Path(data_dir)
    try:
        with archive_lock(data_dir, timeout=lock_timeout):
            report = {
                'mode': 'apply', 'data': str(data_dir), 'keep': keep,
                'busy': False, 'ok': True, 'archived': [], 'errors': [],
                'source_bytes': 0, 'archive_bytes': 0, 'saved_bytes': 0,
            }
            for category in categories:
                runs_dir = data_dir / category
                archive_dir = data_dir / ARCHIVE_DIR_NAME / category
                _cleanup_stale_temp(archive_dir)
                _cleanup_trash(runs_dir, archive_dir)
                for item in _classify_category(data_dir, category, keep):
                    if item['status'] != 'archive':
                        continue
                    try:
                        result = _archive_item(data_dir, item, compresslevel=compresslevel)
                    except Exception as e:
                        report['errors'].append({
                            'category': category, 'name': item['name'],
                            'error': '%s: %s' % (type(e).__name__, e),
                        })
                        report['ok'] = False
                        continue
                    report['archived'].append(result)
                    report['source_bytes'] += result['source_bytes']
                    report['archive_bytes'] += result['archive_size']
                    report['saved_bytes'] += max(0, result['source_bytes'] - result['archive_size'])
            return report
    except ArchiveBusy as e:
        return {
            'mode': 'apply', 'data': str(data_dir), 'keep': keep,
            'busy': True, 'ok': False, 'archived': [], 'errors': [{'error': str(e)}],
            'source_bytes': 0, 'archive_bytes': 0, 'saved_bytes': 0,
        }


def auto_manage(data_dir, *, keep=DEFAULT_KEEP, lock_timeout=0,
                compresslevel=DEFAULT_COMPRESSLEVEL):
    """Best-effort trigger for sync entry points; never raises into the sync."""
    try:
        return apply(data_dir, keep=keep, lock_timeout=lock_timeout,
                     compresslevel=compresslevel)
    except Exception as e:
        return {'mode': 'apply', 'busy': False, 'ok': False,
                'archived': [], 'errors': [{'error': '%s: %s' % (type(e).__name__, e)}],
                'source_bytes': 0, 'archive_bytes': 0, 'saved_bytes': 0}


def verify_all(data_dir):
    data_dir = Path(data_dir)
    root = data_dir / ARCHIVE_DIR_NAME
    rows = []
    if root.is_dir():
        for category in CATEGORIES:
            folder = root / category
            if not folder.is_dir():
                continue
            for archive in sorted(folder.glob('*.tar.gz')):
                try:
                    manifest = verify_archive(archive)
                    rows.append({'archive': str(archive), 'ok': True,
                                 'files': len(manifest['files']),
                                 'size': archive.stat().st_size})
                except Exception as e:
                    rows.append({'archive': str(archive), 'ok': False,
                                 'error': '%s: %s' % (type(e).__name__, e)})
    return {'mode': 'verify-all', 'ok': all(r['ok'] for r in rows), 'archives': rows}


# ---------------------------------------------------------------- CLI

def _mb(n):
    return '%.1f MB' % (n / 1048576.0)


def _print_preview(report):
    print('=== 同步历史预览（只读，不改任何文件）===')
    for category in CATEGORIES:
        items = report['categories'].get(category, [])
        if not items and category not in report['categories']:
            continue
        print('[%s] %d 个运行目录' % (category, len(items)))
        for item in items:
            label = {
                'archive': '归档候选',
                'keep_recent': '保留(最近%d次)' % report['keep'],
                'keep_protected': '保留(当前/断点引用)',
                'keep_incomplete': '保留(未完成/无完成证据)',
            }.get(item['status'], item['status'])
            print('  %-28s %-24s %10s  %s' % (
                item['name'], label, _mb(item['size']), item['reason']))
    print('---')
    print('总计 %s；可归档 %d 个 %s；保留 %s；样本压缩率 %.1f%%（样本 %s）' % (
        _mb(report['source_bytes']), report['eligible_count'], _mb(report['eligible_bytes']),
        _mb(report['kept_bytes']), report['estimated_ratio'] * 100.0,
        _mb(report['sample_bytes'])))
    print('预估归档后约占 %s，可回收原始副本约节省 %s。' % (
        _mb(int(report['eligible_bytes'] * report['estimated_ratio'])),
        _mb(report['estimated_savings_bytes'])))
    print('执行归档：venv\\Scripts\\python.exe sync_history.py --apply')


def _print_apply(report):
    if report.get('busy'):
        print('!! 另一个历史归档任务正在运行，本次跳过。')
        return
    print('=== 同步历史归档 ===')
    for row in report.get('archived', []):
        print('  已归档回收 %s/%s：%s（归档 %s，原 %s）' % (
            row['category'], row['name'], row['action'],
            _mb(row['archive_size']), _mb(row['source_bytes'])))
    for err in report.get('errors', []):
        print('  !! 失败 %s: %s' % (err.get('name', ''), err.get('error')))
    print('完成：归档 %d 个，原 %s -> 归档 %s，节省约 %s%s' % (
        len(report.get('archived', [])), _mb(report.get('source_bytes', 0)),
        _mb(report.get('archive_bytes', 0)), _mb(report.get('saved_bytes', 0)),
        '' if report.get('ok') else '（有失败，原数据已保留，可重试）'))


def main(argv=None):
    parser = argparse.ArgumentParser(description='同步历史无损归档管理')
    parser.add_argument('--data', type=Path, default=None,
                        help='douyin_data 目录（默认按 BRIDGE_HOME/BRIDGE_ACCOUNT_ID 解析）')
    parser.add_argument('--keep', type=int, default=DEFAULT_KEEP,
                        help='最近保留未压缩的运行数（默认 3）')
    parser.add_argument('--preview', action='store_true', help='只读预览（默认动作）')
    parser.add_argument('--apply', action='store_true', help='执行归档并回收已校验的原始副本')
    parser.add_argument('--verify-all', action='store_true', help='重新校验全部归档可读')
    parser.add_argument('--restore', metavar='CATEGORY/NAME',
                        help='把归档解压到 --dest（例如 like_http_runs/20261025_014532）')
    parser.add_argument('--dest', type=Path, default=None, help='--restore 的目标父目录')
    parser.add_argument('--json', action='store_true', help='输出 JSON')
    parser.add_argument('--level', type=int, default=DEFAULT_COMPRESSLEVEL)
    parser.add_argument('--lock-timeout', type=float, default=60.0)
    args = parser.parse_args(argv)

    data_dir = args.data
    if data_dir is None:
        from bridge_paths import DATA
        data_dir = DATA

    if args.restore:
        if '/' not in args.restore:
            parser.error('--restore 需要 CATEGORY/NAME')
        category, name = args.restore.split('/', 1)
        archive = _archive_path(data_dir, category, name)
        dest = args.dest or (data_dir / 'restored-runs')
        target = restore_archive(archive, dest, expected_root=name)
        print('已恢复到 %s' % target)
        return 0

    if args.verify_all:
        result = verify_all(data_dir)
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=1))
        else:
            for row in result['archives']:
                print('%s %s%s' % ('OK ' if row['ok'] else 'BAD', row['archive'],
                                   '' if row['ok'] else ' :: ' + row.get('error', '')))
            print('校验 %d 个归档：%s' % (len(result['archives']), '全部通过' if result['ok'] else '有失败'))
        return 0 if result['ok'] else 1

    if args.apply:
        report = apply(data_dir, keep=args.keep, lock_timeout=args.lock_timeout,
                       compresslevel=args.level)
        if args.json:
            print(json.dumps(report, ensure_ascii=False, indent=1))
        else:
            _print_apply(report)
        return 0 if report.get('ok') else (2 if report.get('busy') else 1)

    report = preview(data_dir, keep=args.keep)
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=1))
    else:
        _print_preview(report)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
