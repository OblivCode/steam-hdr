"""Check display selection, CLI validation, and the command/environment sent to a game."""

import json
import sys

import pytest
from support import snapshot

from steam_hdr.cli import parse_options
from steam_hdr.display import select_display
from steam_hdr.errors import HDRError
from steam_hdr.launch import launch_plan


def test_current_physical_mode_not_scaled_or_preferred():
    assert select_display(snapshot()).pixel_mode == (2560, 1440, 175)
    assert select_display(snapshot(), "DP-1").pixel_mode == (3440, 1440, 175)


def test_invalid_connector_and_mode():
    with pytest.raises(HDRError):
        select_display(snapshot(), "missing")
    data = snapshot()
    data["outputs"][0]["modes"] = []
    assert select_display(data).pixel_mode is None


def test_brightness_controls_are_independent():
    args = parse_options(
        [
            "--sdr",
            "--itm-content-nits",
            "180",
            "--itm-peak-nits",
            "800",
            "--itm-sdr-nits",
            "120",
            "game",
            "a b",
        ]
    )
    command = launch_plan(args, select_display(snapshot())).command
    for flag, value in [
        ("--hdr-sdr-content-nits", "180"),
        ("--hdr-itm-target-nits", "800"),
        ("--hdr-itm-sdr-nits", "120"),
    ]:
        assert command[command.index(flag) + 1] == value
    assert command[-2:] == ("game", "a b")


@pytest.mark.parametrize("mode", [[], ["--gamescope"], ["--sdr"], ["gamescope", "--"]])
def test_inherited_mode_environment_is_overridden(launcher, mode):
    launcher.env.update(
        PROTON_ENABLE_WAYLAND="conflict",
        ENABLE_HDR_WSI="conflict",
        ENABLE_GAMESCOPE_WSI="conflict",
        UNRELATED_SETTING="preserved",
    )
    code = "import json,os; print(json.dumps({k:os.environ.get(k) for k in ['PROTON_ENABLE_WAYLAND','ENABLE_HDR_WSI','ENABLE_GAMESCOPE_WSI','UNRELATED_SETTING']}))"
    result = launcher.run_cli(*mode, sys.executable, "-c", code)
    assert result.returncode == 0, result.stderr
    env = json.loads(result.stdout)
    native = not mode
    assert env["PROTON_ENABLE_WAYLAND"] == ("1" if native else None)
    assert env["ENABLE_HDR_WSI"] == ("1" if native else None)
    assert env["ENABLE_GAMESCOPE_WSI"] == (None if native else "1")
    assert env["UNRELATED_SETTING"] == "preserved"


def test_diagnostics_do_not_create_lease_state(launcher):
    for args in (("--info",), ("--dry-run", "true")):
        result = launcher.run_cli(*args)
        assert result.returncode == 0, result.stderr
    assert not (launcher.root / "run").exists()


def test_gamescope_and_exact_argv(launcher):
    value = 'space "quote" $(do-not-execute) $literal'
    result = launcher.run_cli(
        "--gamescope",
        "--display",
        "DP-1",
        sys.executable,
        "-c",
        "import sys; print(sys.argv[1],end='')",
        value,
    )
    assert result.stdout == value
    assert result.returncode == 0, result.stderr
    args = json.loads((launcher.root / "args").read_text())
    assert args[args.index("-W") + 1] == "3440"
    assert "--hdr-itm-enabled" not in args


def test_itm_overrides_require_expansion_mode(launcher):
    for mode in ([], ["--native"], ["--gamescope"]):
        for flag in ("--itm-content-nits", "--itm-peak-nits", "--itm-sdr-nits"):
            result = launcher.run_cli(*mode, flag, "200", "true")
            assert result.returncode == 2
            assert "require --sdr/--itm" in result.stderr
    for executable in ("gamescope", str(launcher.bin / "gamescope")):
        result = launcher.run_cli("--sdr", "--itm-peak-nits", "800", executable, "--", "true")
        assert result.returncode == 2
    assert launcher.log.read_text() == ""


def test_itm_defaults_and_limits(launcher):
    for mode in ("--sdr", "--itm"):
        result = launcher.run_cli(mode, "--dry-run", "true")
        assert result.returncode == 0, result.stderr
        command = json.loads(result.stdout)["command"]
        for flag, value in (
            ("--hdr-sdr-content-nits", "220"),
            ("--hdr-itm-target-nits", "1000"),
            ("--hdr-itm-sdr-nits", "100"),
        ):
            assert command[command.index(flag) + 1] == value
    for flag, value in (
        ("--itm-peak-nits", "10001"),
        ("--itm-sdr-nits", "1001"),
        ("--itm-content-nits", "0"),
        ("--itm-peak-nits", "nan"),
    ):
        assert launcher.run_cli("--sdr", flag, value, "true").returncode == 2
    for flag in ("--sdr-nits", "--peak-nits"):
        assert launcher.run_cli("--sdr", flag, "200", "true").returncode == 2
    assert launcher.log.read_text() == ""


def test_info_dry_run_requires_command(launcher):
    result = launcher.run_cli("--info", "--dry-run")
    assert result.returncode == 2
    assert "Traceback" not in result.stderr
    assert launcher.log.read_text() == ""


def test_native_does_not_require_gamescope_geometry(launcher):
    data = snapshot()
    data["outputs"][0]["modes"] = []
    launcher.state.write_text(json.dumps(data))
    result = launcher.run_cli("true")
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("mode", [[], ["--gamescope"], ["--sdr"]])
def test_custom_gamescope_path_preserves_command_and_environment(launcher, mode):
    custom = launcher.root / "custom" / "gamescope"
    custom.parent.mkdir()
    (launcher.bin / "gamescope").rename(custom)
    # Keep only fake tools in PATH: the explicit executable must work without a bare gamescope.
    (launcher.bin / "python3").symlink_to(sys.executable)
    launcher.env["PATH"] = str(launcher.bin)
    launcher.env.update(PROTON_ENABLE_WAYLAND="conflict", ENABLE_HDR_WSI="conflict")
    code = "import json,os,sys; print(json.dumps([sys.argv[1], {k:os.environ.get(k) for k in ['PROTON_ENABLE_WAYLAND','ENABLE_HDR_WSI','ENABLE_GAMESCOPE_WSI']}]))"
    command = (str(custom), "--", sys.executable, "-c", code, "literal $value with spaces")
    plan = launch_plan(parse_options([*mode, *command]), select_display(snapshot()))
    assert plan.command == command
    result = launcher.run_cli(*mode, *command)
    assert result.returncode == 0, result.stderr
    value, environment = json.loads(result.stdout)
    assert value == command[-1]
    assert environment == {
        "PROTON_ENABLE_WAYLAND": None,
        "ENABLE_HDR_WSI": None,
        "ENABLE_GAMESCOPE_WSI": "1",
    }
    assert json.loads((launcher.root / "args").read_text()) == list(command[1:])


@pytest.mark.parametrize("mode", [[], ["--gamescope"], ["--sdr"]])
def test_reported_luminance_does_not_enable_native_itm(launcher, mode):
    data = snapshot()
    # Distinct from the fallback: this proves the selected output value is used.
    data["outputs"][0]["sdr-brightness"] = 300
    launcher.state.write_text(json.dumps(data))
    result = launcher.run_cli(*mode, "--dry-run", "true")
    assert result.returncode == 0, result.stderr
    command = json.loads(result.stdout)["command"]
    if not mode:
        assert command == ["true"]
    else:
        assert command[command.index("--hdr-sdr-content-nits") + 1] == "300"
        assert "--hdr-enabled" in command
        assert ("--hdr-itm-enabled" in command) == (mode == ["--sdr"])
        assert ("--hdr-itm-target-nits" in command) == (mode == ["--sdr"])
    # This checks command construction only; diagnostics must not touch the display.
    assert launcher.log.read_text() == ""
