"""Read and change KDE display state through KScreen."""

import json
import math
import re
import subprocess

from .errors import HDRError
from .models import DisplayInfo

DEFAULT_SDR_NITS = 220


def current_mode(data: dict, name: str) -> tuple[int, int, int]:
    """Return current physical width, height, and refresh rounded to integer Hz."""
    for mode in data.get("modes", []):
        if str(mode.get("id")) != str(data.get("currentModeId")):
            continue
        try:
            width = int(mode["size"]["width"])
            height = int(mode["size"]["height"])
            rate = float(mode["refreshRate"])
            if width > 0 and height > 0 and math.isfinite(rate) and rate >= 1:
                return width, height, math.floor(rate + 0.5)
        except (KeyError, TypeError, ValueError, OverflowError):
            break
    raise HDRError(f"cannot determine current pixel mode on {name}")


def sdr_nits(data: dict) -> float:
    """Read KDE SDR content luminance, falling back to 220 nits if unavailable."""
    value = data.get("sdr-brightness", DEFAULT_SDR_NITS)
    try:
        value = float(value)
        if math.isfinite(value) and value > 0:
            return value
    except (ValueError, TypeError):
        pass
    return DEFAULT_SDR_NITS


class KScreen:
    """Query active KDE outputs and apply HDR changes with read-back verification."""

    def snapshot(self) -> dict:
        """Return the KScreen JSON snapshot or raise an actionable launcher error."""
        try:
            result = subprocess.run(
                ["kscreen-doctor", "-j"],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
            data = json.loads(result.stdout)
            if not isinstance(data.get("outputs"), list):
                raise ValueError("missing outputs")
            return data
        except (OSError, subprocess.SubprocessError, ValueError, AttributeError) as exc:
            raise HDRError(
                "cannot read KDE displays; requires a working KDE Wayland session and kscreen-doctor"
            ) from exc

    def select(self, connector: str | None = None) -> DisplayInfo:
        """Select a connected, enabled output, defaulting to the first such output."""
        return select_display(self.snapshot(), connector)

    def set_hdr(self, connector: str, enabled: bool) -> None:
        """Set HDR on a connector and confirm KDE reports the requested state."""
        action = "enable" if enabled else "disable"
        try:
            subprocess.run(
                ["kscreen-doctor", f"output.{connector}.hdr.{action}"],
                check=True,
                capture_output=True,
                text=True,
                timeout=15,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise HDRError(f"failed to {action} HDR on {connector}") from exc
        if self.select(connector).hdr != enabled:
            raise HDRError(f"HDR did not {action} on {connector}")


def select_display(snapshot: dict, connector: str | None = None) -> DisplayInfo:
    """Convert a KScreen snapshot into validated display data for one active output."""
    for output in snapshot["outputs"]:
        if not output.get("connected") or not output.get("enabled"):
            continue
        if connector is not None and output.get("name") != connector:
            continue
        name = output.get("name", "")
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]+", name):
            raise HDRError("unsupported display connector name")
        if not isinstance(output.get("hdr"), bool):
            raise HDRError(f"HDR state unavailable on {name}")
        try:
            pixel_mode = current_mode(output, name)
        except HDRError:
            pixel_mode = None
        return DisplayInfo(name, output["hdr"], pixel_mode, sdr_nits(output))
    raise HDRError(f"no matching active display: {connector or 'first active output'}")
