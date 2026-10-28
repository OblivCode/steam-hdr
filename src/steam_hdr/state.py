"""Own per-connector HDR leases, persistent records, and locking."""

import fcntl
import json
import os
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .display import KScreen
from .errors import HDRError


def process_identity(pid: int) -> str | None:
    """Return Linux process start time, or None for a missing or zombie process."""
    try:
        # comm can contain spaces and parentheses; fields after its final ')'
        # start with state (field 3), so starttime (field 22) is index 19.
        tail = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        if tail[0] == "Z":
            return None
        return tail[19]
    except (OSError, IndexError):
        return None


class HDRLease:
    """Persist this wrapper and child as users of a connector-scoped HDR lease."""

    def __init__(self, backend: KScreen, runtime: Path, connector: str | None):
        """Prepare a lease using the runtime directory and optional output connector."""
        self.backend = backend
        self.runtime = runtime
        self.connector = connector
        self.path: Path | None = None
        self.registered = False
        self.pid = str(os.getpid())

    @contextmanager
    def locked(self):
        """Serialize state access and HDR changes with the runtime file lock."""
        self.runtime.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.runtime.is_symlink() or self.runtime.stat().st_uid != os.getuid():
            raise HDRError("unsafe runtime directory ownership")
        with (self.runtime / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def read(self) -> dict:
        """Load lease records and discard wrappers or children no longer alive."""
        assert self.path is not None
        try:
            state = json.loads(self.path.read_text())
            if not isinstance(state["managed"], bool) or not isinstance(state["users"], dict):
                raise ValueError("invalid state")
        except FileNotFoundError:
            state = {"managed": False, "users": {}}
        except (OSError, ValueError, KeyError, TypeError) as exc:
            raise HDRError(f"invalid HDR state: {self.path}") from exc
        live = {}
        for pid, record in state["users"].items():
            if not isinstance(pid, str) or not pid.isdecimal():
                continue
            # Older versions stored only a wrapper start time.
            if isinstance(record, str):
                record = {"identity": record, "child": None}
            if not isinstance(record, dict):
                raise HDRError(f"invalid HDR state: {self.path}")
            wrapper_alive = process_identity(int(pid)) == record.get("identity")
            child = record.get("child")
            child_alive = (
                isinstance(child, dict)
                and isinstance(child.get("pid"), int)
                and isinstance(child.get("identity"), str)
                and process_identity(child["pid"]) == child["identity"]
            )
            if (wrapper_alive and record.get("identity") is not None) or child_alive:
                live[pid] = record
        state["users"] = live
        return state

    def write(self, state: dict) -> None:
        """Atomically replace this connector's state file."""
        assert self.path is not None
        fd, filename = tempfile.mkstemp(dir=self.runtime, prefix=".state-")
        try:
            with os.fdopen(fd, "w") as handle:
                json.dump(state, handle)
            os.replace(filename, self.path)
        finally:
            Path(filename).unlink(missing_ok=True)

    def acquire(self):
        """Register this wrapper and enable HDR only when it was previously off."""
        with self.locked():
            # Select and read HDR under the same lock used by release.
            display = self.backend.select(self.connector)
            self.connector = display.name
            self.path = self.runtime / f"{display.name}.json"
            state = self.read()
            identity = process_identity(os.getpid())
            if identity is None:
                raise HDRError("cannot determine launcher process identity")
            state["users"][self.pid] = {"identity": identity, "child": None}
            if not display.hdr:
                state["managed"] = True
            # Save ownership before changing HDR, including partial failures.
            self.write(state)
            self.registered = True
            if not display.hdr:
                self.backend.set_hdr(display.name, True)
            return display

    def track_child(self, pid: int) -> None:
        """Persist a gated child's identity before allowing it to execute."""
        with self.locked():
            state = self.read()
            identity = process_identity(pid)
            if identity is None or self.pid not in state["users"]:
                raise HDRError("cannot register child process identity")
            state["users"][self.pid]["child"] = {"pid": pid, "identity": identity}
            self.write(state)

    def release(self) -> None:
        """Drop this wrapper and restore managed HDR after the final live user exits."""
        if not self.registered:
            return
        with self.locked():
            state = self.read()
            state["users"].pop(self.pid, None)
            self.write(state)
            if not state["users"] and state["managed"]:
                # On failure leave managed=True for a future cleanup retry.
                self.backend.set_hdr(self.connector, False)
                state["managed"] = False
                self.write(state)
            self.registered = False
