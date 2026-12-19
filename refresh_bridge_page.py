"""Refresh frontend scripts and styles from existing page data; never run collection.

Default is read-only. Use --write to atomically update douyin_data/Bridge.html.
The page shell is preserved except for legacy brand copy. The build marker
and decoded runtime data are preserved.
Current styles are installed alongside current scripts so legacy pages can migrate.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import tempfile

from bridge_security import html_json

ROOT = Path(__file__).resolve().parent
CONSTANTS = {"DATA": "DATA", "BATCHES": "BATCH_META", "CATS": "CAT_META",
             "PROTOCOL": "PROTOCOL", "BUILD": "BUILD"}
TOKENS = re.compile(r"__(DATA|BATCHES|CATS|PROTOCOL|BUILD|SHELL|SNAPSHOT)__")
SCRIPTS = re.compile(r"<script\b[^>]*>(.*?)</script\s*>", re.I | re.S)


def runtime_values(script):
    decoder = json.JSONDecoder()
    values = {}
    for token, name in CONSTANTS.items():
        matches = list(re.finditer(r"^const " + name + r"\s*=\s*", script, re.M))
        if len(matches) != 1:
            raise ValueError("expected one runtime constant: " + name)
        value, end = decoder.raw_decode(script, matches[0].end())
        if not re.match(r"\s*;", script[end:]):
            raise ValueError("invalid runtime constant boundary: " + name)
        values[token] = value
    return values


def digest(values):
    return hashlib.sha256(json.dumps(values, ensure_ascii=False, sort_keys=True,
                                    allow_nan=False).encode("utf-8")).hexdigest()


def refresh(path, write=False):
    # Account preparation owns the operation lock. Keep arbitrary files and
    # read-only diagnostics on the independent reference implementation.
    if write and path.name == 'Bridge.html' and path.parent.name == 'douyin_data':
        from bridge_accounts import native_builder
        tool = native_builder()
        if tool:
            import subprocess
            base = path.resolve().parent.parent
            scoped = base.parent.name == 'accounts' and re.fullmatch('[a-f0-9]{32}', base.name)
            env = dict(os.environ, LOCALBOX_ROOT=str(ROOT),
                       BRIDGE_HOME=str(base.parent.parent if scoped else base),
                       BRIDGE_ACCOUNT_ID=base.name if scoped else 'legacy')
            flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
            with subprocess.Popen([str(tool), '--managed', '--refresh', '--write'],
                                  cwd=ROOT, env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, creationflags=flags) as process:
                output, _ = process.communicate()
                if process.returncode:
                    raise ValueError('本地页面升级未完成，请检查页面格式和写入权限')
                return json.loads(output)
    original = path.read_bytes()
    html = original.decode("utf-8")
    matches = [m for m in SCRIPTS.finditer(html) if re.search(r"^const DATA\s*=", m[1], re.M)]
    if len(matches) != 1:
        raise ValueError("expected one generated runtime script")
    match = matches[0]
    values = runtime_values(match[1])
    snapshots = re.findall(r"快照 (\d{4}-\d{2}-\d{2} \d{2}:\d{2})", html)
    if not snapshots or len(set(snapshots)) != 1:
        raise ValueError("expected a single consistent existing snapshot timestamp")
    from bridge_frontend import load_assets
    assets = load_assets()
    source = assets["JS"]
    replacements = {key: html_json(value) for key, value in values.items()}
    replacements["SNAPSHOT"] = snapshots[0]
    if "__SHELL__" in source:
        from bridge_frontend import load_template
        replacements["SHELL"] = html_json(hashlib.sha1(load_template().encode("utf-8")).hexdigest()[:12])
    script = TOKENS.sub(lambda m: replacements[m[1]], source)
    if re.search(r"</script\b", script, re.I):
        raise ValueError("unsafe inline script terminator")
    if runtime_values(script) != values:
        raise ValueError("runtime data changed during refresh")
    # Migrate only known shell markup; never replace brand text in library data.
    shell = html[:match.start()]
    for old, new in (
        ("<title>Bridge</title>", "<title>Local Box</title>"),
        ("<h1>Bridge</h1>", "<h1>Local Box</h1>"),
        ('id="trebuild" title="按 exclude.json 重写 Bridge.html（',
         'id="trebuild" title="按 exclude.json 重建库页面（'),
    ):
        shell = shell.replace(old, new)
    updated = shell + html[match.start():match.start(1)] + "\n" + script + "\n" + html[match.end(1):]
    if len(re.findall(r'<script\s+src="bridge-auth\.js"\s*>', updated)) != 1:
        raise ValueError("expected existing adjacent private capability script")
    if 'src="bridge-account.js"' not in updated:
        updated = updated.replace('<script src="bridge-auth.js"></script>', '<script src="bridge-auth.js"></script>\n<script src="bridge-account.js"></script>')
    # Older pages retain their shell; the current script reparents the same native
    # controls into the sidebar. Upgrade its paired stylesheet in the same guarded
    # atomic write, without touching library records or private adjacent scripts.
    css = assets["CSS"]
    if re.search(r"</style\b", css, re.I):
        raise ValueError("unsafe inline style terminator")
    styles = list(re.finditer(r"<style\b[^>]*>.*?</style\s*>", updated, re.I | re.S))
    identified = [m for m in styles if re.search(r'\bid=[\'"]bridgeStyles[\'"]', m[0], re.I)]
    stylesheet = '<style id="bridgeStyles">' + css + '</style>'
    if len(identified) == 1:
        style = identified[0]
        updated = updated[:style.start()] + stylesheet + updated[style.end():]
    elif not identified and styles:
        # Legacy anonymous styles may contain local customizations. Preserve them
        # verbatim; install the current named sheet afterward so layout upgrades.
        end = styles[-1].end()
        updated = updated[:end] + stylesheet + updated[end:]
    else:
        raise ValueError("expected an existing frontend stylesheet")
    encoded = updated.encode("utf-8")
    if write and encoded != original:
        temp_name = None
        try:
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".bridge-refresh-",
                                             suffix=".tmp", delete=False) as temp:
                temp_name = temp.name
                temp.write(encoded)
                temp.flush()
                os.fsync(temp.fileno())
            if path.read_bytes() != original:
                raise RuntimeError("page changed concurrently; update cancelled")
            os.replace(temp_name, path)
        finally:
            if temp_name and os.path.exists(temp_name):
                os.unlink(temp_name)
        reread = path.read_text(encoding="utf-8")
        found = [m for m in SCRIPTS.finditer(reread) if re.search(r"^const DATA\s*=", m[1], re.M)]
        if len(found) != 1 or runtime_values(found[0][1]) != values:
            raise RuntimeError("page read-back verification failed")
    return {"written": write and encoded != original, "would_change": encoded != original,
            "page_sha256": hashlib.sha256(encoded).hexdigest(),
            "runtime_sha256_before": digest(values), "runtime_sha256_after": digest(runtime_values(script)),
            "rows": {key: len(rows) for key, rows in values["DATA"].items()},
            "build": values["BUILD"], "snapshot": snapshots[0]}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    print(json.dumps(refresh(ROOT / "douyin_data" / "Bridge.html", args.write), ensure_ascii=False))


if __name__ == "__main__":
    main()
