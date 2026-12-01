"""Parse validated options, coordinate the launch, and report outcomes."""

import argparse
import json
import math
import os
import shutil
import sys
from pathlib import Path

from .display import KScreen
from .errors import HDRError
from .launch import apply_environment, is_custom_gamescope, launch_plan
from .models import ITMOptions, LaunchOptions
from .process import Supervisor
from .state import HDRLease


def positive(value: str) -> float:
    """Parse a finite positive numeric CLI value."""
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError("must be a finite positive number")
    return number


def parser() -> argparse.ArgumentParser:
    """Build the command-line interface and its mode-specific options."""
    result = argparse.ArgumentParser(
        description="HDR launcher for KDE Plasma Wayland (native by default)",
        epilog="Steam: steam-hdr [options] %command%. --sdr expands SDR into HDR; it does not force SDR output.",
    )
    mode = result.add_mutually_exclusive_group()
    mode.add_argument(
        "--native",
        dest="mode",
        action="store_const",
        const="native",
        help="direct Proton Wayland HDR (default)",
    )
    mode.add_argument(
        "--gamescope",
        dest="mode",
        action="store_const",
        const="gamescope",
        help="native HDR / normal SDR through Gamescope",
    )
    mode.add_argument(
        "--sdr",
        "--itm",
        dest="mode",
        action="store_const",
        const="sdr",
        help="Gamescope SDR-to-HDR expansion; disable in-game HDR",
    )
    result.set_defaults(mode="native", window="-f")
    result.add_argument("--display", help="KDE connector; default first connected, enabled output")
    window = result.add_mutually_exclusive_group()
    window.add_argument("--fullscreen", "-f", dest="window", action="store_const", const="-f")
    window.add_argument("--borderless", "-b", dest="window", action="store_const", const="-b")
    window.add_argument("--windowed", dest="window", action="store_const", const="")
    result.add_argument(
        "--itm-content-nits",
        type=positive,
        help="SDR content luminance in ITM mode; default KDE display setting, fallback 220",
    )
    result.add_argument(
        "--itm-peak-nits",
        type=positive,
        help="ITM target only, not native HDR peak (default 1000)",
    )
    result.add_argument(
        "--itm-sdr-nits", type=positive, help="ITM SDR input reference (default 100)"
    )
    result.add_argument(
        "--info",
        action="store_true",
        help="report selected display without changing HDR",
    )
    result.add_argument(
        "--dry-run",
        action="store_true",
        help="show launch plan without changing HDR or launching",
    )
    result.add_argument("command", nargs=argparse.REMAINDER)
    return result


def parse_options(argv=None) -> LaunchOptions:
    """Validate CLI arguments before display or runtime operations."""
    argument_parser = parser()
    args = argument_parser.parse_args(argv)
    if args.command[:1] == ["--"]:
        args.command.pop(0)
    if not args.command and (not args.info or args.dry_run):
        argument_parser.error("missing command")
    itm_overrides = (args.itm_content_nits, args.itm_peak_nits, args.itm_sdr_nits)
    if any(value is not None for value in itm_overrides):
        if args.mode != "sdr" or is_custom_gamescope(args.command):
            argument_parser.error(
                "--itm-* brightness overrides require --sdr/--itm managed Gamescope mode"
            )
    if (args.itm_peak_nits is not None and args.itm_peak_nits > 10000) or (
        args.itm_sdr_nits is not None and args.itm_sdr_nits > 1000
    ):
        argument_parser.error("ITM limits: peak <= 10000 nits; input <= 1000 nits")
    return LaunchOptions(
        command=tuple(args.command),
        mode=args.mode,
        window=args.window,
        display=args.display,
        itm=ITMOptions(
            content_nits=args.itm_content_nits,
            **({"peak_nits": args.itm_peak_nits} if args.itm_peak_nits is not None else {}),
            **({"sdr_nits": args.itm_sdr_nits} if args.itm_sdr_nits is not None else {}),
        ),
        info=args.info,
        dry_run=args.dry_run,
    )


def launch(options: LaunchOptions, lease: HDRLease) -> int:
    """Acquire HDR, build the plan, await the child, and restore owned HDR."""
    status = 1
    with Supervisor() as supervisor:
        try:
            display = lease.acquire()
            plan = launch_plan(options, display)
            environment = apply_environment(plan, os.environ)
            print(f"steam-hdr: {display.name}, mode {options.mode}", file=sys.stderr)
            status = supervisor.run(plan.command, environment, lease.track_child)
        except FileNotFoundError as exc:
            print(f"steam-hdr: command not found: {exc.filename}", file=sys.stderr)
            status = 127
        except (HDRError, OSError) as exc:
            print(f"steam-hdr: {exc}", file=sys.stderr)
        finally:
            try:
                lease.release()
            except (HDRError, OSError) as exc:
                print(
                    f"steam-hdr: HDR restoration failed: {exc}; state retained for retry",
                    file=sys.stderr,
                )
                if status == 0:
                    status = 1
    return status


def main(argv=None) -> int:
    """Validate the host and options, then report or run the requested launch."""
    if not sys.platform.startswith("linux"):
        print("steam-hdr: requires Linux and KDE Plasma Wayland", file=sys.stderr)
        return 1
    options = parse_options(argv)
    if shutil.which("kscreen-doctor") is None:
        print(
            "steam-hdr: kscreen-doctor is required (KDE Plasma Wayland)",
            file=sys.stderr,
        )
        return 1
    backend = KScreen()
    try:
        if options.info or options.dry_run:
            display = backend.select(options.display)
            info = {
                "display": display.name,
                "hdr": display.hdr,
                "sdr_nits": display.sdr_nits,
            }
            if options.dry_run:
                plan = launch_plan(options, display)
                info.update(command=plan.command, environment=dict(plan.environment))
            print(json.dumps(info, indent=2))
            return 0
        # Custom commands use their requested executable, even when it is outside PATH.
        gamescope = options.command[0] if is_custom_gamescope(options.command) else None
        if gamescope is None and options.mode in ("gamescope", "sdr"):
            gamescope = "gamescope"
        if gamescope is not None and shutil.which(gamescope) is None:
            raise HDRError(f"{gamescope} is required for this mode")
        runtime = (
            Path(os.environ.get("XDG_RUNTIME_DIR", f"/run/user/{os.getuid()}")) / "steam-hdr-python"
        )
        lease = HDRLease(backend, runtime, options.display)
        return launch(options, lease)
    except (HDRError, OSError) as exc:
        print(f"steam-hdr: {exc}", file=sys.stderr)
        return 1
