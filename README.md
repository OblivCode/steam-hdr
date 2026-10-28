# steam-hdr

A small Python launcher for HDR on **Linux / KDE Plasma Wayland**. Native HDR
is the default; Gamescope is an explicit alternative.

## Requirements

- Python 3.10 or newer; uv for development and installation.
- A working KDE Plasma Wayland HDR display and `kscreen-doctor`.
- A Proton build supporting the requested HDR/Wayland variables for Windows games.
- Gamescope for `--gamescope`, `--sdr`, or custom Gamescope launches.

No third-party Python runtime dependencies; jq and the flock command are no
longer needed. Other desktop environments and Flatpak Steam are not yet validated.

## Install / update

From this folder:

```sh
uv sync
uv run pytest
uv tool install --editable --force .
steam-hdr --help
```

`uv tool install` creates an isolated environment and puts the command in uv's
user executable directory (normally `~/.local/bin`). Ensure that directory is
on the PATH inherited by Steam; `uv tool update-shell` helps configure a shell,
but you may need to restart Steam or log in again. For an immediate workaround,
use the command's absolute path in Steam.

Editable deployment means source changes take effect without copying a script.
After changing dependencies or entry points, rerun the install command.
`--force` replaces an existing command with this name: back up an unmanaged
launcher first. Uninstall with `uv tool uninstall steam-hdr`. A non-editable
install (`uv tool install --force .`) does not depend on keeping this source tree.

## Usage

```text
steam-hdr %command%
steam-hdr --gamescope %command%
steam-hdr --sdr %command%
steam-hdr --gamescope --display DP-1 %command%
steam-hdr --sdr --itm-peak-nits 1000 --itm-sdr-nits 100 %command%
steam-hdr gamescope -f --hdr-enabled -- %command%
```

- Default / `--native`: direct Proton Wayland HDR. Enable HDR inside the game.
- `--gamescope`: native HDR or normal SDR presentation through Gamescope.
- `--sdr` / `--itm`: expand SDR into HDR using inverse tone mapping. Disable
  in-game HDR. This does **not** force SDR output. The old `--auto` name is removed.
- No wrapper: normal Steam launch, useful for SDR-only games.
- `--fullscreen` (default), `--borderless`, `--windowed`: managed Gamescope modes.
- Custom Gamescope commands pass through unchanged.

Options after the command belong to the command. Use `--` to end wrapper options.
Game arguments are passed directly, without shell evaluation.

## Behaviour

The first connected, enabled KScreen output is selected unless `--display` names
another connector. Gamescope is configured from that display's **current physical
pixel mode**, not scaled desktop size or preferred maximum. Its advertised refresh
is rounded to integer Hz; no separate FPS limiter or physical monitor mode change
is requested. KDE still controls window placement.

Normal SDR presentation follows the selected display's KDE `sdr-brightness`
setting, falling back to 220 nits. Optional ITM defaults
to a **1000-nit target** and a separate **100-nit input reference**. Those are
defaults, not measurements of your panel. Override them for another monitor.
Native HDR peak brightness remains an in-game calibration setting.

Mode selection also overrides conflicting inherited mode variables: native mode
sets `PROTON_ENABLE_WAYLAND` and `ENABLE_HDR_WSI` and removes
`ENABLE_GAMESCOPE_WSI`; Gamescope modes do the reverse. Other environment settings
are preserved. Dry-run JSON uses `null` to show a variable that will be removed.

Optional overrides apply only with `--sdr` / `--itm`:

| Flag | Purpose | Default |
|---|---|---|
| `--itm-peak-nits` | SDR-to-HDR peak target | 1000 nits |
| `--itm-sdr-nits` | SDR input reference for expansion | 100 nits |
| `--itm-content-nits` | SDR content luminance in ITM mode | KDE setting, fallback 220 nits |

These flags are rejected in native, normal Gamescope, and custom passthrough
modes. The former `--peak-nits` and `--sdr-nits` names are removed.

## Verification and limitations

Read-only diagnostics:

```sh
steam-hdr --info
steam-hdr --gamescope --dry-run /usr/bin/true
```

Diagnostics never toggle HDR or launch the supplied command. They still need
access to the running KDE session.

Display selection, HDR activation and restoration are serialized under a file
lock. Per-connector state lives in `$XDG_RUNTIME_DIR/steam-hdr-python` (or
`/run/user/UID/steam-hdr-python`). Leases record wrapper and direct-child process IDs plus start times.
Existing HDR stays on. HDR enabled by the wrapper is restored after the last
tracked wrapper and direct child for that connector exit. Failed restoration retains ownership
for a future retry. Activation is verified before starting the command.

INT, TERM and HUP are forwarded to the direct child, which is awaited before
cleanup. Descendant lifetime depends on the launcher / Gamescope / Proton; a
command that detaches immediately is not supported as a reliable lifetime marker.
SIGKILL or a host crash cannot run cleanup. A later launch preserves a killed
wrapper's lease while its direct child survives, then prunes the record after that
child exits. Restoration needs a subsequent launch; no recovery service runs in
the background. Finish active sessions before updating from wrapper-only state.
The wrapper cannot infer manual HDR ownership changes made while games run.

The Python runtime state is separate from the old Bash wrapper's state. Finish
old wrapper sessions before switching installations. No real game/display tests
are run automatically by the test suite; it uses fake KScreen and Gamescope.

Architecture, terminology, and design decisions: [DESIGN.md](DESIGN.md).

## Development

```sh
uv run ruff check .
uv run ruff format --check .
uv run pytest
uv build
```

The pinned development interpreter is Python 3.12; package support starts at 3.10.
Tests cover physical-mode selection, independent luminance controls, argument
forwarding, exit codes, concurrency, signals and activation failures. Keep changes
small and preserve the HDR-only scope. Platform backends can be added when needed;
there is no backend plugin framework in this first version.

References: [uv tools](https://docs.astral.sh/uv/concepts/tools/),
[Gamescope options](https://github.com/ValveSoftware/gamescope/blob/master/src/main.cpp).
