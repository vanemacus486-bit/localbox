"""Apply the small desktop bridge adapter to template and current local page.

Does not rebuild data, change BUILD/stamp, or alter page layout. Idempotent.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MARKER = "const PROTOCOL_FULL = 'tiktokbridge:full';"
ADAPTER = """
// Native desktop host supplies this bridge; browser/file mode keeps its protocol launcher.
function launchBridge(uri){
  if (typeof window.bridgeDesktop === 'function') window.bridgeDesktop(uri);
  else location.href = uri;
}
"""
REPLACEMENTS = {
    "location.href = 'tiktokbridge:play';": "launchBridge('tiktokbridge:play');",
    "location.href = uri || PROTOCOL;": "launchBridge(uri || PROTOCOL);",
    "location.href = 'tiktokbridge:rebuild';": "launchBridge('tiktokbridge:rebuild');",
}


def adapt(source):
    if 'function launchBridge(uri)' not in source:
        assert source.count(MARKER) == 1, 'Protocol declaration missing or ambiguous'
        position = source.index('\n', source.index(MARKER))
        source = source[:position+1] + ADAPTER + source[position+1:]
    for old, new in REPLACEMENTS.items():
        if old in source:
            assert source.count(old) == 1, old
            source = source.replace(old, new)
        else:
            assert source.count(new) == 1, new
    return source


if __name__ == '__main__':
    targets = [ROOT / 'assets' / 'frontend' / 'bridge.js', ROOT / 'douyin_data' / 'Bridge.html']
    # Read and validate both before applying any writes.
    changes = [(path, path.read_text(encoding='utf-8')) for path in targets]
    adapted = [(path, original, adapt(original)) for path, original in changes]
    for path, original, revised in adapted:
        if revised != original:
            path.write_text(revised, encoding='utf-8', newline='\n')
            print('Adapted', path.name)
        else:
            print('Already adapted', path.name)
