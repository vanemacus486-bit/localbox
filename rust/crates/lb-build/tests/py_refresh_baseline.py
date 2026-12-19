"""Print `refresh_bridge_page.refresh(page, write=False)` as one JSON object.

Read-only: it never touches the page it is given (and never the real page).
Used by the ignored `refresh_real_page_matches_python` test to compare the Rust
port against the Python original byte for byte.

Usage:  venv/Scripts/python.exe rust/crates/lb-build/tests/py_refresh_baseline.py PAGE.html
"""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]
sys.path.insert(0, str(ROOT))

import refresh_bridge_page  # noqa: E402

FIELDS = ("written", "would_change", "page_sha256", "runtime_sha256_before",
          "runtime_sha256_after", "rows", "build", "snapshot")


def main():
    page = Path(sys.argv[1])
    result = refresh_bridge_page.refresh(page, write=False)
    print(json.dumps({key: result[key] for key in FIELDS}, ensure_ascii=False))


if __name__ == "__main__":
    main()
