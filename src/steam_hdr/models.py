"""Immutable validated inputs, detected display state, and launch output."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ITMOptions:
    """ITM luminance controls in nits; content follows KDE when unset."""

    content_nits: float | None = None
    peak_nits: float = 1000
    sdr_nits: float = 100


@dataclass(frozen=True)
class LaunchOptions:
    """Validated user choices and command arguments for one launcher invocation."""

    command: tuple[str, ...]
    mode: str
    window: str
    display: str | None
    itm: ITMOptions
    info: bool
    dry_run: bool


@dataclass(frozen=True)
class DisplayInfo:
    """Selected output state; pixel mode is width, height, and rounded refresh Hz."""

    name: str
    hdr: bool
    pixel_mode: tuple[int, int, int] | None
    sdr_nits: float


@dataclass(frozen=True)
class LaunchPlan:
    """Immutable command and environment assignments; None removes an inherited key."""

    command: tuple[str, ...]
    environment: tuple[tuple[str, str | None], ...]
