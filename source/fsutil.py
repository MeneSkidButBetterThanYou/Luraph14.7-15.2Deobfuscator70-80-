"""File operations that survive Windows sharing violations.

On Windows a file that was just written is often held open for a moment by
another process (antivirus scan, Search indexer, an editor or the GUI
previewing the output, a luau.exe that has not exited yet). os.replace then
fails with PermissionError [WinError 32]. Retry for a few seconds, then fall
back to copy + delete."""
import gc
import os
import shutil
import sys
import time

_RETRY_WINERRORS = (5, 32, 33)   # access denied, sharing violation, lock violation


def _transient(exc):
    return isinstance(exc, PermissionError) or getattr(exc, "winerror", None) in _RETRY_WINERRORS


def replace(src, dst, attempts=None, delay=0.25):
    """os.replace with retries; copy fallback when the rename keeps failing.
    Raises the last error if the file still cannot be moved."""
    if attempts is None:
        attempts = int(os.environ.get("DEOB_REPLACE_RETRIES", "20"))
    last = None
    for i in range(max(1, attempts)):
        try:
            os.replace(src, dst)
            return dst
        except OSError as exc:
            if not _transient(exc):
                raise
            last = exc
            if i == 0:
                # PyPy (big inputs) closes files only at GC: a leaked read
                # handle in this very process is the usual holder
                gc.collect()
                continue
            time.sleep(min(delay * (1.5 ** i), 2.0))
    # the source may be open for reading only (scanner): copying still works
    try:
        shutil.copyfile(src, dst)
    except OSError:
        raise last
    try:
        os.remove(src)
    except OSError:
        # dst is a valid copy; a leftover src is overwritten by the next write
        print("[!] could not remove %s (in use by another process); kept a copy at %s" % (src, dst),
              file=sys.stderr)
    return dst


def remove(path, attempts=None, delay=0.25):
    """os.remove that tolerates a missing file and Windows sharing violations.
    Returns True when the file is gone. Never raises for a held file: when it
    cannot be deleted it is truncated (so stale content cannot be reused) and
    a warning is printed."""
    if attempts is None:
        attempts = int(os.environ.get("DEOB_REPLACE_RETRIES", "20"))
    for i in range(max(1, attempts)):
        try:
            os.remove(path)
            return True
        except FileNotFoundError:
            return True
        except OSError as exc:
            if not _transient(exc):
                raise
            if i == 0:
                gc.collect()
                continue
            time.sleep(min(delay * (1.5 ** i), 2.0))
    try:
        open(path, "w").close()
    except OSError:
        pass
    print("[!] could not remove %s (in use by another process); emptied it instead" % path, file=sys.stderr)
    return False


def try_replace(src, dst):
    """replace() that reports instead of raising. Returns True when moved."""
    try:
        replace(src, dst)
        return True
    except OSError as exc:
        print("[!] could not move %s -> %s: %s" % (src, dst, exc), file=sys.stderr)
        return False
