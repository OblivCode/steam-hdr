"""Construct commands and environment changes without performing I/O."""

from collections.abc import Sequence
from pathlib import Path

from .errors import HDRError
from .models import DisplayInfo, LaunchOptions, LaunchPlan


def is_custom_gamescope(command: Sequence[str]) -> bool:
    """Recognize a caller-owned Gamescope command, including explicit paths."""
    return bool(command) and Path(command[0]).name == "gamescope"


def launch_plan(options: LaunchOptions, display: DisplayInfo) -> LaunchPlan:
    """Build the command and environment policy without starting a process."""
    command = options.command
    changes = {"DXVK_HDR": "1", "PROTON_ENABLE_HDR": "1", "PROTON_ENABLE_AMD_AGS": "1"}
    changes.update(mode_environment(options))
    if is_custom_gamescope(command):
        return LaunchPlan(tuple(command), tuple(changes.items()))
    if options.mode == "native":
        return LaunchPlan(tuple(command), tuple(changes.items()))
    if display.pixel_mode is None:
        raise HDRError(f"cannot determine current pixel mode on {display.name}")
    width, height, refresh = display.pixel_mode
    # Ordinary SDR presentation follows KDE; overrides belong to ITM mode only.
    sdr = display.sdr_nits
    if options.mode == "sdr" and options.itm.content_nits is not None:
        sdr = options.itm.content_nits
    wrapped = ["gamescope"]
    if options.window:
        wrapped.append(options.window)
    wrapped += [
        "-W",
        str(width),
        "-H",
        str(height),
        "-w",
        str(width),
        "-h",
        str(height),
        "-r",
        str(refresh),
        "--adaptive-sync",
        "--hdr-enabled",
        "--hdr-sdr-content-nits",
        f"{sdr:g}",
    ]
    if options.mode == "sdr":
        wrapped += [
            "--hdr-itm-enabled",
            "--hdr-itm-target-nits",
            f"{options.itm.peak_nits:g}",
            "--hdr-itm-sdr-nits",
            f"{options.itm.sdr_nits:g}",
        ]
    return LaunchPlan(tuple(wrapped) + ("--",) + command, tuple(changes.items()))


def mode_environment(options: LaunchOptions) -> dict[str, str | None]:
    """Declare mode-owned variables; None explicitly removes inherited values."""
    native = options.mode == "native" and not is_custom_gamescope(options.command)
    return {
        "PROTON_ENABLE_WAYLAND": "1" if native else None,
        "ENABLE_HDR_WSI": "1" if native else None,
        "ENABLE_GAMESCOPE_WSI": None if native else "1",
    }


def apply_environment(plan: LaunchPlan, inherited: dict[str, str]) -> dict[str, str]:
    """Apply explicit assignments/removals while preserving unrelated variables."""
    environment = inherited.copy()
    for name, value in plan.environment:
        if value is None:
            environment.pop(name, None)
        else:
            environment[name] = value
    return environment
