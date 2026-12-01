"""Check child supervision and HDR ownership through launch, failure, and shutdown."""

import json
import os
import signal
import subprocess
import sys
import time

import pytest
from support import snapshot

from steam_hdr.process import Supervisor
from steam_hdr.state import process_identity


def test_signal_during_registration_prevents_command_execution(launcher):
    marker = launcher.root / "should-not-run"
    with Supervisor() as supervisor:
        result = supervisor.run(
            ["touch", str(marker)], launcher.env, lambda _pid: os.kill(os.getpid(), signal.SIGTERM)
        )
    assert result == 143
    assert not marker.exists()


def test_failed_child_registration_never_executes(launcher):
    marker = launcher.root / "should-not-run"
    with Supervisor() as supervisor:
        with pytest.raises(OSError, match="registration failed"):
            supervisor.run(
                ["touch", str(marker)],
                launcher.env,
                lambda _pid: (_ for _ in ()).throw(OSError("registration failed")),
            )
    assert not marker.exists()


def test_parent_killed_before_registration_never_executes(launcher):
    (ready, marker) = (launcher.root / "gated-pid", launcher.root / "should-not-run")
    code = (
        "import time,pathlib; from steam_hdr.process import Supervisor; s=Supervisor(); s.__enter__(); s.run(['touch',"
        + repr(str(marker))
        + "],__import__('os').environ.copy(),lambda pid: (pathlib.Path("
        + repr(str(ready))
        + ").write_text(str(pid)),time.sleep(30)))"
    )
    parent = subprocess.Popen([sys.executable, "-c", code], env=launcher.env)
    launcher.add_cleanup(lambda: parent.poll() is None and parent.kill())
    launcher.wait_for(ready.exists)
    pid = int(ready.read_text())
    # Readiness is published inside registration, before the child may exec.
    parent.kill()
    parent.wait(timeout=5)
    launcher.wait_for(lambda: process_identity(pid) is None)
    assert not marker.exists()


def test_killed_wrapper_retains_live_child_lease(launcher):
    (ready, release) = (launcher.root / "orphan-pid", launcher.root / "release-orphan")
    code = (
        "import os,pathlib,time; pathlib.Path("
        + repr(str(ready))
        + ").write_text(str(os.getpid()));\nwhile not pathlib.Path("
        + repr(str(release))
        + ").exists(): time.sleep(.01)"
    )
    wrapper = launcher.start(sys.executable, "-c", code)
    launcher.wait_for(ready.exists)
    pid = int(ready.read_text())
    launcher.add_cleanup(release.touch)
    # SIGKILL skips wrapper cleanup; the surviving child must keep HDR leased.
    wrapper.kill()
    wrapper.wait(timeout=5)
    assert process_identity(pid) is not None
    assert launcher.run_cli("true").returncode == 0
    assert "hdr.disable" not in launcher.log.read_text()
    release.touch()
    launcher.wait_for(lambda: process_identity(pid) is None)
    assert launcher.run_cli("true").returncode == 0
    assert launcher.log.read_text().count("hdr.disable") == 1


def test_plan_failure_restores_hdr_without_child(launcher):
    data = snapshot()
    data["outputs"][0]["modes"] = []
    launcher.state.write_text(json.dumps(data))
    result = launcher.run_cli("--gamescope", "true")
    assert result.returncode == 1
    assert "current pixel mode" in result.stderr
    assert launcher.log.read_text().count("hdr.disable") == 1
    assert not (launcher.root / "args").exists()


def test_missing_command_reports_127_and_restores_hdr(launcher):
    result = launcher.run_cli("steam-hdr-nonexistent-test-command")
    assert result.returncode == 127, result.stderr
    assert "command not found" in result.stderr
    assert launcher.log.read_text().count("hdr.disable") == 1


def test_native_exit_status_and_restoration(launcher):
    result = launcher.run_cli(
        sys.executable,
        "-c",
        "import json,os,sys; "
        "assert os.environ['PROTON_ENABLE_WAYLAND']=='1'; "
        "assert json.load(open(os.environ['MOCK_STATE']))['outputs'][0]['hdr']; "
        "sys.exit(17)",
    )
    assert result.returncode == 17, result.stderr
    assert launcher.log.read_text().splitlines() == [
        "output.DP-2.hdr.enable",
        "output.DP-2.hdr.disable",
    ]


def test_dry_run_and_existing_hdr_do_not_toggle(launcher):
    assert launcher.run_cli("--dry-run", "true").returncode == 0
    assert launcher.log.read_text() == ""
    launcher.state.write_text(json.dumps(snapshot(True)))
    assert launcher.run_cli("true").returncode == 0
    assert launcher.log.read_text() == ""


@pytest.mark.parametrize("failure", ["FAIL_ENABLE", "IGNORE_ENABLE", "FAIL_AFTER_ENABLE"])
def test_activation_failure_does_not_launch(launcher, failure):
    # A successful exit is insufficient: read-back must confirm HDR before launch.
    # A command may also change HDR before failing, so ownership must permit cleanup.
    launcher.env[failure] = "1"
    marker = launcher.root / "ran"
    result = launcher.run_cli("touch", str(marker))
    assert result.returncode != 0
    assert not marker.exists()
    assert not json.loads(launcher.state.read_text())["outputs"][0]["hdr"]
    state = json.loads((launcher.root / "run/steam-hdr-python/DP-2.json").read_text())
    assert state == {"managed": False, "users": {}}
    assert launcher.log.read_text().splitlines() == [
        "output.DP-2.hdr.enable",
        "output.DP-2.hdr.disable",
    ]


def test_restore_failure_retains_ownership_for_retry(launcher):
    launcher.env["FAIL_DISABLE"] = "1"
    assert launcher.run_cli("true").returncode == 1
    state_file = launcher.root / "run/steam-hdr-python/DP-2.json"
    state = json.loads(state_file.read_text())
    assert state["managed"]
    assert state["users"] == {}
    del launcher.env["FAIL_DISABLE"]
    assert launcher.run_cli("true").returncode == 0
    assert not json.loads(state_file.read_text())["managed"]


def test_stale_process_identity_is_pruned(launcher):
    # A recycled PID is not the old owner when its start time differs.
    launcher.state.write_text(json.dumps(snapshot(True)))
    directory = launcher.root / "run/steam-hdr-python"
    directory.mkdir(parents=True)
    (directory / "DP-2.json").write_text(
        json.dumps({"managed": True, "users": {str(os.getpid()): "wrong-start-time"}})
    )
    result = launcher.run_cli("true")
    assert result.returncode == 0, result.stderr
    assert launcher.log.read_text().splitlines() == ["output.DP-2.hdr.disable"]


def test_connectors_have_independent_ownership(launcher):
    code = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch();\nwhile not pathlib.Path(sys.argv[2]).exists(): time.sleep(.01)"
    first = launcher.start(
        sys.executable, "-c", code, str(launcher.root / "ready-1"), str(launcher.root / "exit-1")
    )
    launcher.wait_for((launcher.root / "ready-1").exists)
    second = launcher.start(
        "--display",
        "DP-1",
        sys.executable,
        "-c",
        code,
        str(launcher.root / "ready-2"),
        str(launcher.root / "exit-2"),
    )
    launcher.wait_for((launcher.root / "ready-2").exists)
    (launcher.root / "exit-1").touch()
    assert first.wait(timeout=5) == 0
    data = json.loads(launcher.state.read_text())
    assert not data["outputs"][0]["hdr"]
    assert data["outputs"][1]["hdr"]
    (launcher.root / "exit-2").touch()
    assert second.wait(timeout=5) == 0


def test_overlapping_launches_restore_after_last(launcher):
    (first_ready, second_ready) = (launcher.root / "first", launcher.root / "second")
    (release_first, release_second) = (
        launcher.root / "release-first",
        launcher.root / "release-second",
    )
    code = "import pathlib,sys,time; pathlib.Path(sys.argv[1]).touch();\nwhile not pathlib.Path(sys.argv[2]).exists(): time.sleep(.01)"
    first = launcher.start(sys.executable, "-c", code, str(first_ready), str(release_first))
    launcher.wait_for(first_ready.exists)
    second = launcher.start(sys.executable, "-c", code, str(second_ready), str(release_second))
    launcher.wait_for(second_ready.exists)
    # Both children are ready, so releasing one must preserve the shared lease.
    release_first.touch()
    assert first.wait(timeout=5) == 0
    assert "hdr.disable" not in launcher.log.read_text()
    release_second.touch()
    assert second.wait(timeout=5) == 0
    assert launcher.log.read_text().splitlines() == [
        "output.DP-2.hdr.enable",
        "output.DP-2.hdr.disable",
    ]


def test_signal_waits_for_child_before_restoring(launcher):
    (ready, stopped) = (launcher.root / "ready", launcher.root / "stopped")
    code = (
        "import signal,time,pathlib;\ndef stop(*_):\n time.sleep(.25)\n pathlib.Path("
        + repr(str(stopped))
        + ").touch()\n raise SystemExit(0)\nsignal.signal(signal.SIGTERM,stop)\npathlib.Path("
        + repr(str(ready))
        + ").touch()\nwhile True: time.sleep(.01)"
    )
    process = launcher.start(sys.executable, "-c", code)
    launcher.wait_for(ready.exists)
    process.send_signal(signal.SIGTERM)
    # The child delays exit for 250 ms; restoration must wait through that delay.
    time.sleep(0.08)
    assert "hdr.disable" not in launcher.log.read_text()
    assert process.wait(timeout=5) == 143
    assert stopped.exists()
    assert "hdr.disable" in launcher.log.read_text()
