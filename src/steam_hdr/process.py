"""Supervise the direct child and forward signals independently of HDR state."""

import os
import signal
import subprocess
import sys
from collections.abc import Callable

# The child cannot execute until its caller has durably recorded its identity.
# EOF means the parent died or registration failed; exec preserves PID/start time.
_GATED_EXEC = """
import os, sys
fd = int(sys.argv[1])
try:
    ready = os.read(fd, 1)
finally:
    os.close(fd)
if ready != b"1":
    raise SystemExit(1)
try:
    os.execvpe(sys.argv[2], sys.argv[2:], os.environ)
except FileNotFoundError as exc:
    print(f"steam-hdr: command not found: {exc.filename}", file=sys.stderr)
    raise SystemExit(127)
except OSError as exc:
    print(f"steam-hdr: {exc}", file=sys.stderr)
    raise SystemExit(1)
"""


class Supervisor:
    """Keep signal handling active throughout coordinator setup and cleanup."""

    def __init__(self):
        """Initialize child tracking and save signal state when entered."""
        self.requested = 0
        self.child = None
        self.executing = False
        self.previous = {}

    def forward(self, signum, _frame):
        """Record a received signal and forward it to an executing direct child."""
        self.requested = signum
        if self.child is not None and self.executing:
            try:
                self.child.send_signal(signum)
            except ProcessLookupError:
                pass

    def __enter__(self):
        """Install forwarding handlers and return this supervisor."""
        self.previous = {
            sig: signal.signal(sig, self.forward)
            for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)
        }
        return self

    def __exit__(self, *_):
        """Restore the signal handlers that were active before supervision."""
        for sig, handler in self.previous.items():
            signal.signal(sig, handler)

    def run(self, command, environment, on_start: Callable[[int], None] = lambda _pid: None):
        """Await a direct child; normalize signal exits to shell exit statuses."""
        if self.requested:
            return 128 + self.requested
        read_fd, write_fd = os.pipe()
        try:
            self.child = subprocess.Popen(
                [sys.executable, "-c", _GATED_EXEC, str(read_fd), *command],
                env=environment,
                close_fds=True,
                pass_fds=(read_fd,),
            )
            os.close(read_fd)
            read_fd = None
            on_start(self.child.pid)
            if not self.requested:
                os.write(write_fd, b"1")
                self.executing = True
        except BaseException:
            # Closing the gate releases a waiting helper without running the command.
            os.close(write_fd)
            write_fd = None
            if self.child is not None:
                self.child.wait()
            raise
        finally:
            if read_fd is not None:
                os.close(read_fd)
            if write_fd is not None:
                os.close(write_fd)
        if self.requested:
            self.forward(self.requested, None)
        result = self.child.wait()
        return 128 + self.requested if self.requested else (128 - result if result < 0 else result)
