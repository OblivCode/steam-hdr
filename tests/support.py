"""Fake display commands and CLI helpers; these never touch the real display."""

import json
import os
import subprocess
import sys
import time
from contextlib import ExitStack
from pathlib import Path


def snapshot(hdr=False):
    return {
        "outputs": [
            {
                "name": name,
                "connected": True,
                "enabled": True,
                "hdr": hdr,
                "sdr-brightness": 220,
                "currentModeId": "current",
                "size": {"width": 1280, "height": 720},
                "modes": [
                    {
                        "id": "preferred",
                        "size": {"width": 7680, "height": 4320},
                        "refreshRate": 240,
                    },
                    {
                        "id": "current",
                        "size": {"width": width, "height": 1440},
                        "refreshRate": 174.962,
                    },
                ],
            }
            for name, width in [("DP-2", 2560), ("DP-1", 3440)]
        ]
    }


class LauncherHarness:
    """Run the CLI against isolated display and runtime state in a temporary directory."""

    def __init__(self, root):
        self.cleanups = ExitStack()
        self.root = root
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.state = self.root / "display.json"
        self.log = self.root / "log"
        self.state.write_text(json.dumps(snapshot()))
        self.log.touch()
        fake = self.bin / "kscreen-doctor"
        fake.write_text("""#!/usr/bin/env python3
import json, os, sys
from pathlib import Path
p=Path(os.environ['MOCK_STATE']); data=json.loads(p.read_text())
arg=sys.argv[1]
if arg=='-j': print(json.dumps(data)); raise SystemExit()
_,name,_,action=arg.split('.')
with open(os.environ['MOCK_LOG'],'a') as f: f.write(arg+'\\n')
if action=='enable' and os.environ.get('FAIL_ENABLE'): raise SystemExit(7)
if action=='enable' and os.environ.get('IGNORE_ENABLE'): raise SystemExit()
if action=='disable' and os.environ.get('FAIL_DISABLE'): raise SystemExit(7)
for output in data['outputs']:
 if output['name']==name: output['hdr']=action=='enable'
p.write_text(json.dumps(data))
if action=='enable' and os.environ.get('FAIL_AFTER_ENABLE'): raise SystemExit(7)
""")
        fake.chmod(0o755)
        fake = self.bin / "gamescope"
        fake.write_text("""#!/usr/bin/env python3
import os,sys,json
from pathlib import Path
Path(os.environ['MOCK_ARGS']).write_text(json.dumps(sys.argv[1:]))
i=sys.argv.index('--'); os.execvp(sys.argv[i+1],sys.argv[i+1:])
""")
        fake.chmod(0o755)
        self.env = os.environ.copy()
        self.env.update(
            PATH=str(self.bin) + os.pathsep + self.env["PATH"],
            PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"),
            XDG_RUNTIME_DIR=str(self.root / "run"),
            MOCK_STATE=str(self.state),
            MOCK_LOG=str(self.log),
            MOCK_ARGS=str(self.root / "args"),
        )

    def add_cleanup(self, callback):
        """Register cleanup in reverse order, including when a test fails."""
        self.cleanups.callback(callback)

    def run_cli(self, *args, **kwargs):
        """Run the real CLI with fake display commands and isolated ownership state."""
        return subprocess.run(
            [sys.executable, "-m", "steam_hdr", *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=10,
            **kwargs,
        )

    def start(self, *args):
        """Start a wrapper and ensure it is reaped if an assertion interrupts the test."""
        child = subprocess.Popen(
            [sys.executable, "-m", "steam_hdr", *args],
            env=self.env,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )

        def reap():
            if child.poll() is None:
                child.kill()
            child.wait(timeout=5)

        self.add_cleanup(reap)
        return child

    def wait_for(self, predicate):
        """Wait for a readiness condition instead of assuming subprocess startup speed."""
        until = time.monotonic() + 5
        while time.monotonic() < until:
            if predicate():
                return
            time.sleep(0.01)
        raise AssertionError("timed out waiting for child readiness")
