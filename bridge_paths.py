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
