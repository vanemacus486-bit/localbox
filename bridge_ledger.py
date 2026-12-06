"""Shared account-ledger mutex: threads and independent worker/manager processes.

Pass any ledger path in the account's douyin_data directory. All ledgers in
that directory share one permanent sidecar (never lock the replaced JSON inode).
"""
from contextlib import contextmanager
import errno
import os
from pathlib import Path
import threading
import time

FEATURE = 'account-ledger-lock-v1'
_guard = threading.Lock()
_states = {}
_pid = os.getpid()


def _state(directory):
    global _pid, _guard, _states
    # A fork must not inherit a possibly owned Python thread lock.
    if _pid != os.getpid():
        _pid, _guard, _states = os.getpid(), threading.Lock(), {}
    with _guard:
        return _states.setdefault(directory, (threading.RLock(), threading.local()))


@contextmanager
def lock_for(ledger):
    """Block until this account is writable; reentrant within the owning thread."""
    directory = Path(ledger).resolve().parent
    lock, local = _state(os.path.normcase(str(directory)))
    with lock:
        if getattr(local, 'held', False):
            yield
            return
        directory.mkdir(parents=True, exist_ok=True)
        with (directory / '.bridge-ledger.lock').open('a+b') as handle:
            handle.seek(0, 2)
            if not handle.tell():
                handle.write(b'0')
                handle.flush()
            handle.seek(0)
            if os.name == 'nt':
                import msvcrt
                while True:
                    try:
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                            raise
                        time.sleep(.01)
            else:
                import fcntl
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
            local.held = True
            try:
                yield
            finally:
                local.held = False
                handle.seek(0)
                if os.name == 'nt':
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
