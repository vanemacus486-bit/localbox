"""Private local files. Importing this module never reads or writes credentials."""
import argparse
import os
from pathlib import Path
import secrets

HERE = Path(__file__).resolve().parent
from bridge_paths import DATA
PRIVATE = DATA / ".private"


def _data(root):
    return DATA if Path(root).resolve() == HERE else Path(root) / "douyin_data"
TEMPLATE_NAMES = ("fav_http_template.json", "like_http_template.json")


def template_path(name="fav_http_template.json", root=HERE):
    if name not in TEMPLATE_NAMES:
        raise ValueError("unknown credential template")
    private = _data(root) / ".private" / name
    return private if private.exists() else _data(root) / name


def write_private(path, data):
    """Exclusive creation and owner-only mode where supported; never overwrite."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "wb") as stream:
        stream.write(data)


def migrate_templates(root=HERE):
    """Copy legacy bytes once. Keep originals and all session values unchanged."""
    copied = []
    for name in TEMPLATE_NAMES:
        old = _data(root) / name
        new = old.parent / ".private" / name
        if old.is_file() and not new.exists():
            try:
                write_private(new, old.read_bytes())
                copied.append(name)
            except FileExistsError:
                pass
    return copied


def capability(root=HERE):
    path = _data(root) / ".private" / "resolver.token"
    if not path.exists():
        try:
            write_private(path, secrets.token_hex(32).encode("ascii"))
        except FileExistsError:
            pass
    value = path.read_text(encoding="ascii").strip()
    if len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("invalid local capability file; repair explicitly")
    return value


def prepare_local(root=HERE):
    """Explicit startup/build step; never called by read-only imports/tests."""
    migrate_templates(root)
    value = capability(root)
    script = ('/* Private local capability. Do not publish or serve this file. */\n'
              'window.BRIDGE_AUTH = "' + value + '";\n')
    dest = _data(root) / "bridge-auth.js"
    if not dest.exists() or dest.read_text(encoding="utf-8") != script:
        tmp = dest.with_name("bridge-auth." + secrets.token_hex(8) + ".tmp")
        try:
            write_private(tmp, script.encode("utf-8"))
            os.replace(tmp, dest)
        finally:
            tmp.unlink(missing_ok=True)
    return value


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Prepare ignored Bridge local credentials")
    parser.parse_args()
    prepare_local()
    print("Local credential files prepared (values suppressed).")
