"""Offline parity and failure checks. All writes go to a temporary library under rust/target."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import time

RUST = Path(__file__).resolve().parent
ROOT = RUST.parent
EXE = 'lb-build.exe' if os.name == 'nt' else 'lb-build'
FILES = ('Bridge.html', 'Bridge-data.js', 'build_fingerprint.json')


def check(condition, message):
    if not condition:
        raise AssertionError(message)


def run(cmd, home, account='legacy', engine='python', success=True):
    env = dict(os.environ, BRIDGE_HOME=str(home), LOCALBOX_ROOT=str(ROOT),
               BRIDGE_ACCOUNT_ID=account, LOCALBOX_ENGINE=engine, PYTHONUTF8='1')
    start = time.perf_counter()
    result = subprocess.run(cmd, cwd=ROOT, env=env, capture_output=True, timeout=180)
    elapsed = time.perf_counter() - start
    check((result.returncode == 0) == success,
          f'{Path(cmd[0]).name} exited {result.returncode}, expected success={success}')
    return result.stdout, elapsed


def digest(path):
    return hashlib.sha256(path.read_bytes()).digest()


def dimensions(path):
    return struct.unpack('>II', path.read_bytes()[16:24])


def prepare(home, real):
    data = home / 'douyin_data'
    covers = data / 'covers'
    covers.mkdir(parents=True)
    if real:
        # Never copy a profile, personal state, request template or local capability.
        source = ROOT / 'douyin_data'
        for name in ('favorites.json', 'likes.json', 'exclude.json', 'recycle.json'):
            if (source / name).is_file():
                shutil.copy2(source / name, data / name)
        if (ROOT / 'categories.json').is_file():
            shutil.copy2(ROOT / 'categories.json', home / 'categories.json')
        for p in (source / 'covers').iterdir():
            if p.is_file():
                (covers / p.name).touch()
    else:
        def save(path, obj):
            path.write_text(json.dumps(obj, ensure_ascii=False), encoding='utf-8')
        rows = [dict(aweme_id=str(1000 + i), seq=i, desc='雨夜 #街拍 </script> & __DATA__ \u2028📷',
                     author='测试', author_uid=123, publish='2026-02-01 10:00', duration_ms=12345.6,
                     collect_window='2026-01' if i % 2 else '2026-10', like_window='?',
                     cover='https://example.invalid/test.jpg') for i in range(427)]
        save(data / 'favorites.json', rows)
        save(data / 'likes.json', rows[1:4])
        save(data / 'recycle.json', {'1002': dict(at='2026-02-01', reason='manual', ts=123)})
        save(data / 'exclude.json', {'hot': {'1001': {}}})
        save(home / 'categories.json', {'categories': [dict(id='hot', tags=['街拍'], cap=33),
                                                       dict(id='night', tags=['雨夜'], cap=120)]})
        (covers / '1000.jpg').touch()
    (data / 'Bridge.html').write_text('const BUILD = 171;', encoding='utf-8')
    return data


def compare(home, exe, real):
    data = prepare(home, real)
    py = [sys.executable, '-B', ROOT / 'douyin_lib.py', '--no-covers']
    _, py_time = run(py, home)
    expected = {name: digest(data / name) for name in FILES}
    for name in FILES:
        (data / name).rename(home / name)
    stamp = dimensions(data / 'stamp.png')
    (data / 'Bridge.html').write_text('const BUILD = 171;', encoding='utf-8')
    output, rust_time = run([exe, '--no-covers'], home, engine='rust')
    summary = json.loads(output)
    for name in FILES:
        if expected[name] != digest(data / name):
            a, b = (home / name).read_bytes(), (data / name).read_bytes()
            i = next((i for i,(x,y) in enumerate(zip(a,b)) if x!=y), min(len(a),len(b)))
            raise AssertionError(f'{name} differs at offset {i}, sizes {len(a)} and {len(b)}, LF-normalized match={a.replace(bytes([13,10]),bytes([10]))==b.replace(bytes([13,10]),bytes([10]))}')
    check(stamp == dimensions(data / 'stamp.png') == (272, 100), 'stamp dimensions')
    print(f'Byte match HTML + JS + fingerprint, stamp OK. Python {py_time:.3f}s Rust {rust_time:.3f}s. Counts {list(summary["rows"].values())}',flush=True)
    skip, _ = run([exe], home, engine='rust')
    check(json.loads(skip)['skipped'], 'unchanged inputs must skip')
    check(json.loads((data / 'progress.json').read_text('utf-8'))['stage']==0,'progress did not finish')
    py_refresh = 'from refresh_bridge_page import refresh,Path; import os; refresh(Path(os.environ["BRIDGE_HOME"])/"Bridge.html",write=True)'
    run([sys.executable, '-B', '-c', py_refresh], home)
    run([exe, '--refresh', '--write'], home, engine='rust')
    check(digest(data / 'Bridge.html') == digest(home / 'Bridge.html'), 'refresh bytes differ')
    check(b'__SHELL__' not in (data / 'Bridge.html').read_bytes(), 'unresolved shell version')
    result, _ = run([exe, '--refresh', '--write'], home, engine='rust')
    check(not json.loads(result)['written'], 'repeat refresh rewrote page')
    baseline = [digest(data / name) for name in (*FILES, 'stamp.png')]
    (data / 'likes.json').write_bytes(b'[{')
    run([exe, '--no-covers'], home, engine='rust', success=False)
    check([digest(data / name) for name in (*FILES, 'stamp.png')] == baseline, 'broken input changed published files')
    second = 'a' * 32
    run([exe,'--no-covers'], home, second, 'rust')
    check((home / 'accounts' / second / 'douyin_data' / 'Bridge.html').is_file(), 'empty account failed')
    check(digest(data / 'Bridge.html') == baseline[0], 'account leaked')
    run([exe,'--no-covers'], home, '../bad', 'rust', False)
    sys.path.insert(0, str(ROOT))
    from bridge_accounts import operation_lock
    with operation_lock(home):
        run([exe,'--no-covers'],home,second,'rust',False)
    print('Refresh bytes + idempotence, skip, corrupt input, account isolation, Python/Rust operation lock OK')


if __name__ == '__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--real-copy',action='store_true',help='read the legacy library metadata, copy only into an isolated temporary folder')
    parser.add_argument('--installed',action='store_true')
    args=parser.parse_args()
    exe=(RUST / ('bin' if args.installed else 'target/release') / EXE)
    check(exe.is_file(), 'Build the release binary first')
    (RUST / 'target').mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=RUST / 'target') as sandbox:
        compare(Path(sandbox),exe,args.real_copy)
