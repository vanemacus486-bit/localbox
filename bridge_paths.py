"""Process-scoped account paths. Never select an account inside a running worker."""
import os
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
HOME = Path(os.environ.get('BRIDGE_HOME', ROOT)).resolve()
ACCOUNT = os.environ.get('BRIDGE_ACCOUNT_ID', 'legacy')
if ACCOUNT != 'legacy' and not re.fullmatch(r'[a-f0-9]{32}', ACCOUNT):
    raise ValueError('invalid account scope')
BASE = HOME if ACCOUNT == 'legacy' else HOME / 'accounts' / ACCOUNT
DATA = BASE / 'douyin_data'
PROFILE = BASE / '.browser-profile'
CATEGORIES = BASE / 'categories.json'
PORT = int(os.environ.get('BRIDGE_PORT', '9021'))


from functools import lru_cache


@lru_cache(maxsize=1)
def _load_engine():
    import ctypes
    library = ROOT / 'rust' / 'bin' / ('lb_data.dll' if os.name == 'nt' else 'liblb_data.so')
    if not library.is_file():
        return None
    dll = ctypes.CDLL(str(library))
    dll.lb_call_v1.argtypes = [ctypes.c_char_p]
    dll.lb_call_v1.restype = ctypes.c_void_p
    dll.lb_free_v1.argtypes = [ctypes.c_void_p]
    dll.lb_free_v1.restype = None
    return dll


def local_call(operation, payload, *, base=BASE):
    """None signals an unavailable/disabled native implementation before any I/O."""
    mode = os.environ.get('LOCALBOX_ENGINE', 'auto')
    if mode == 'python':
        return None
    dll = _load_engine()
    if dll is None:
        if mode == 'rust':
            raise OSError('缺少 Rust 数据模块，请运行 rust/build.ps1')
        return None
    import ctypes
    import json
    message = json.dumps({'op': operation, 'base': str(base), 'payload': payload},
                         ensure_ascii=False, allow_nan=False).encode('utf-8')
    pointer = dll.lb_call_v1(message)
    if not pointer:
        raise OSError('Rust 数据模块未返回结果')
    try:
        result = json.loads(ctypes.string_at(pointer))
    finally:
        dll.lb_free_v1(pointer)
    if 'error' in result:
        raise ValueError(result['error'])
    return result['value']
