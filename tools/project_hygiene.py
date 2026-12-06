"""Conservative root-only diagnostics archiver. Dry run unless --apply is explicit."""
import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
ARCHIVE = Path('archive/diagnostics-20261123')
# A family prefix must end at an underscore, digit, extension, or end of name.
FAMILY = re.compile(r'^(?:_(?:analyze|shot|check|tokens|g|h|py)(?=[_\d.]|$)|scratch_js(?=[_.]|$)|_bridge_script_check(?=[_.]|$))')
EXCLUDED = {'.git', 'venv', 'node_modules', '__pycache__', '_runs', 'archive',
            '.alma-snapshots', 'accounts', 'douyin_data', 'shots', 'desktop/packages',
            'desktop/runtime', 'desktop/profile', '.reasonix'}
TEXT = {'.py', '.pyw', '.js', '.ts', '.json', '.jsonl', '.md', '.txt', '.css',
        '.html', '.ps1', '.cmd', '.bat', '.vbs', '.cs', '.csproj', '.xml', '.toml',
        '.ini', '.cfg', '.yml', '.yaml', '.sh', '.gitignore'}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def excluded(relative):
    return any(part.startswith(('.browser-profile', '.login-profile')) for part in relative.parts) or any(
        relative == Path(name) or Path(name) in relative.parents for name in EXCLUDED)


def source_files(root):
    """Scan source, docs, historical scripts and launchers; omit runtime/private data."""
    def fail(error):
        raise error
    for base, dirs, files in os.walk(root, followlinks=False, onerror=fail):
        base = Path(base)
        dirs[:] = sorted(d for d in dirs if not excluded((base / d).relative_to(root))
                         and not (base / d).is_symlink() and not (base / d).is_junction())
        for name in sorted(files):
            path = base / name
            if path.suffix.lower() in TEXT or name in {'AGENTS.md', '.gitignore'}:
                yield path


def read_source(path):
    raw = path.read_bytes()
    return raw.decode('utf-16' if raw.startswith((b'\xff\xfe', b'\xfe\xff')) else 'utf-8-sig')


def inspect(root=ROOT):
    root = Path(root).resolve()
    candidates = sorted(p for p in root.iterdir() if p.is_file() and FAMILY.match(p.name)
                        and p.suffix.lower() in {'.py', '.js', '.css', '.txt'})
    references = {p.name: [] for p in candidates}
    errors = []
    scanned = []
    patterns = {p.name: re.compile(r'(?<![\w])(?:' + re.escape(p.name) +
                                 ('|' + re.escape(p.stem) if p.suffix == '.py' else '') +
                                 r')(?![\w])', re.I) for p in candidates}
    for source in source_files(root):
        rel = source.relative_to(root).as_posix()
        try:
            text = read_source(source)
            scanned.append({'path': rel, 'sha256': digest(source)})
        except (OSError, UnicodeError) as exc:
            errors.append({'path': rel, 'error': str(exc)})
            continue
        folded = text.casefold()
        for candidate in candidates:
            needle = candidate.stem if candidate.suffix == '.py' else candidate.name
            if source == candidate or needle.casefold() not in folded:
                continue
            if not patterns[candidate.name].search(text):
                continue
            for number, line in enumerate(text.splitlines(), 1):
                if patterns[candidate.name].search(line):
                    references[candidate.name].append({'path': rel, 'line': number})
    rows = []
    for path in candidates:
        reasons = []
        if references[path.name]:
            reasons.append('referenced')
        if errors:
            reasons.append('incomplete reference scan')
        if path.is_symlink():
            reasons.append('symlink')
        if path.suffix == '.py':
            # Relocation changes __file__, imports and relative I/O. Do not rewrite one-offs.
            try:
                text = read_source(path)
                tree = ast.parse(text)
                if '__file__' in text or re.search(r'\b(?:open|Path|chdir|sys\.path)\s*\(', text):
                    reasons.append('relocation-sensitive paths')
                if any(isinstance(n, ast.ImportFrom) and n.level for n in ast.walk(tree)):
                    reasons.append('relative imports')
                if any(isinstance(n, ast.Call) and not (isinstance(n.func, ast.Name) and n.func.id == 'print')
                       for n in ast.walk(tree)):
                    reasons.append('unverified relocation-sensitive calls')
                local = {p.stem for p in root.glob('*.py')} | {p.name for p in root.iterdir() if p.is_dir()}
                for node in ast.walk(tree):
                    names = ([a.name for a in node.names] if isinstance(node, ast.Import) else
                             [node.module or ''] if isinstance(node, ast.ImportFrom) else [])
                    if any(name.split('.')[0] in local for name in names):
                        reasons.append('project imports')
                        break
            except (OSError, UnicodeError, SyntaxError) as exc:
                reasons.append('unverified Python: ' + str(exc))
        target = root / ARCHIVE / path.name
        if target.exists() or target.is_symlink():
            reasons.append('archive target exists')
        rows.append({'name': path.name, 'sha256': digest(path), 'references': references[path.name],
                     'reasons': reasons, 'eligible': not reasons})
    return {'root': str(root), 'archive': ARCHIVE.as_posix(), 'root_files_before': sum(
        p.is_file() for p in root.iterdir()), 'scanned': scanned, 'scan_errors': errors,
        'candidates': rows, 'moved': []}


def execute(root=ROOT, apply=False):
    root = Path(root).resolve()
    report = inspect(root)
    if apply:
        # Recheck the complete scan immediately before any move, failing closed on drift.
        fresh = inspect(root)
        if fresh != report:
            raise RuntimeError('Reference scan changed; rerun dry-run')
        destination = root / ARCHIVE
        for part in [root / 'archive', destination]:
            if part.is_symlink() or part.is_junction():
                raise RuntimeError('Archive must not be a link: ' + str(part))
        for row in report['candidates']:
            if not row['eligible']:
                continue
            source, target = root / row['name'], destination / row['name']
            if digest(source) != row['sha256'] or source.is_symlink():
                raise RuntimeError('Candidate changed: ' + row['name'])
            destination.mkdir(parents=True, exist_ok=True)
            # Windows rename fails if the destination exists. No delete/copy cleanup.
            if os.name != 'nt':
                raise RuntimeError('Apply requires Windows exclusive rename semantics')
            source.rename(target)
            if digest(target) != row['sha256']:
                raise RuntimeError('Archive verification failed: ' + row['name'])
            report['moved'].append(row['name'])
    report['root_files_after'] = sum(p.is_file() for p in root.iterdir())
    report['root_file_reduction'] = report['root_files_before'] - report['root_files_after']
    report['apply'] = apply
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true', help='move proven unreferenced one-offs; never delete data')
    parser.add_argument('--root', type=Path, default=ROOT, help='project root (temporary fixtures supported)')
    parser.add_argument('--json', action='store_true', help='print full reference evidence')
    args = parser.parse_args(argv)
    try:
        report = execute(args.root, args.apply)
    except (OSError, RuntimeError) as exc:
        print('Hygiene refused: ' + str(exc), file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        print('APPLY' if args.apply else 'DRY RUN (use --apply to move)')
        for row in report['candidates']:
            print(('MOVE ' if row['eligible'] else 'KEEP ') + row['name'] +
                  (': ' + ', '.join(row['reasons']) if row['reasons'] else ''))
        print('Scanned %d source files; scan errors %d; moved %d; root files %d -> %d (reduction %d)' % (
            len(report['scanned']), len(report['scan_errors']), len(report['moved']),
            report['root_files_before'], report['root_files_after'], report['root_file_reduction']))
    return 2 if report['scan_errors'] else 0


if __name__ == '__main__':
    sys.exit(main())
