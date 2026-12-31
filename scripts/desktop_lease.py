"""Single-instance window lease for the local AstraChat desktop launcher."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "runtime/wechat-native"


class WindowLease:
    """The UI lease covers the entire window lifetime; repeated opens signal focus."""

    def __init__(self, name="desktop-window"):
        self.handle = None
        self.lock_path = DATA / (name + ".lock")
        self.show_path = DATA / (name + ".show")

    def acquire(self):
        DATA.mkdir(parents=True, exist_ok=True)
        self.handle = self.lock_path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                if self.handle.seek(0, os.SEEK_END) == 0:
                    self.handle.write(b"0")
                    self.handle.flush()
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.handle.close()
            self.handle = None
            self.show_path.touch()
            return False

    def close(self):
        if self.handle:
            try:
                if os.name == "nt":
                    import msvcrt
                    self.handle.seek(0)
                    msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            except OSError:
                pass
            finally:
                self.handle.close()
                self.handle = None
