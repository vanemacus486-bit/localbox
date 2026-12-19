"""Assemble the editable frontend sources into the standalone HTML template.

This module only reads assets/frontend; it does not import the library builder,
read account data, or write generated files. Runtime data placeholders are left
for douyin_lib.main() (and synthetic browser fixtures) to fill.
"""
import re
from pathlib import Path


_FRONTEND = Path(__file__).resolve().parent / "assets" / "frontend"
_ASSET_TOKEN = re.compile(r"__BRIDGE_(CSS|JS)__")


def load_assets():
    """Read base assets and installed progressive modules in one fixed order."""
    css = (_FRONTEND / "bridge.css").read_text(encoding="utf-8")
    js = [(_FRONTEND / name).read_text(encoding="utf-8")
          for name in ("accounts.js", "bridge.js")]
    # Search helpers are needed by the first render in bridge.js.
    search = _FRONTEND / "library-search.js"
    if search.is_file():
        js.insert(1, search.read_text(encoding="utf-8"))
    for name in ("comments.css",):
        path = _FRONTEND / name
        if path.is_file():
            css += "\n" + path.read_text(encoding="utf-8")
    for name in ("playback-tools.js", "operations-tools.js", "comments.js", "player-marks.js", "player-frame.js",
                 "player-seek.js", "player-keys.js", "library-author.js",
                 "library-classify.js", "library-organize.js"):
        path = _FRONTEND / name
        if path.is_file():
            js.append(path.read_text(encoding="utf-8"))
    return {"CSS": css, "JS": "\n".join(js)}


def load_template():
    """Return one HTML string with CSS/JS inlined, independent of the cwd.

    Read fresh on each call so builds and diagnostics use current asset edits.
    Missing files and invalid assembly tokens fail before any output is written.
    """
    template = (_FRONTEND / "bridge.html").read_text(encoding="utf-8")
    for token in ("__BRIDGE_CSS__", "__BRIDGE_JS__"):
        if template.count(token) != 1:
            raise ValueError("bridge.html must contain exactly one " + token)
    assets = load_assets()
    # A callback preserves JS/CSS backslashes and replaces only shell tokens.
    return _ASSET_TOKEN.sub(lambda match: assets[match.group(1)], template)
