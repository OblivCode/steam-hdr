# Architecture and design

The launcher coordinates KDE HDR ownership around one direct child. Runtime
dependencies stay in Python's standard library. The package uses focused modules
without a backend framework or dependencies on other launcher projects.

## Modules and dependencies

- `models.py` defines frozen `LaunchOptions`, `ITMOptions`, `DisplayInfo`, and
  `LaunchPlan` values. Validated requests, detected display data, and constructed
  plans are separate from mutable runtime state.
- `cli.py` parses and validates options, checks dependencies, coordinates the
  lifecycle, and reports results. `__main__.py` and the installed console entry
  point both call `cli.main`; `__init__.py` contains only the package description.
- `display.py` owns KScreen queries and verified HDR changes. It normalizes the
  selected output into immutable display information. Missing physical geometry
  is tolerated until a managed Gamescope plan needs it.
- `launch.py` constructs commands and environment changes without I/O. It applies
  explicit mode policy to a copy of the inherited environment.
- `state.py` alone owns HDR lease records, file locking, process identity checks,
  and activation/restoration. It depends on the display backend.
- `process.py` handles the direct child, launch gating, signals, and exit status.
  It knows nothing about HDR; the coordinator supplies a child-registration
  callback. `errors.py` supplies the shared actionable error type.

ITM defaults live in `ITMOptions`; KDE brightness fallback lives in `display.py`.
Runtime PID, child, signal, registration, and state-file information stay in their
owning lease or supervisor instance.

## Display and command construction

A **connector** is KDE's output identifier, such as `DP-1` or `HDMI-A-1`.
State is tracked per connector so launches on different displays do not restore
each other's HDR state. Selecting a connector chooses the HDR target and source
of Gamescope dimensions; KDE still decides where the game window appears.
Gamescope uses the current physical pixel mode, with refresh rounded to integer
Hz. Command arguments remain an argument vector, without shell evaluation.

Normal SDR presentation follows KDE's per-display brightness. ITM overrides are
accepted only in managed SDR-to-HDR mode so they cannot imply control over a
native HDR game's calibration. Native HDR brightness remains the game's concern.
ITM content luminance and input reference are separate Gamescope controls. Input
reference defaults to 100 nits; peak target defaults to 1000 nits. Content luminance
follows KDE, with a 220-nit fallback. Defaults are not panel measurements.

All modes set `DXVK_HDR`, `PROTON_ENABLE_HDR`, and `PROTON_ENABLE_AMD_AGS` to `1`.
Native mode sets `PROTON_ENABLE_WAYLAND` and `ENABLE_HDR_WSI` to `1` and removes
`ENABLE_GAMESCOPE_WSI`. Managed and custom Gamescope modes remove the two native
variables and set `ENABLE_GAMESCOPE_WSI` to `1`. Unrelated inherited variables are
preserved. A plan records removals as `None` (JSON `null` in dry-run output).

## Lifecycle and recovery

Diagnostics select the display and optionally construct a plan; they never
acquire a lease or create runtime state. A normal launch installs signal handlers,
acquires a lease, builds a plan, awaits the child, releases the lease, and restores
the original handlers. Acquisition and release serialize display reads and HDR
changes under the same file lock. Ownership is saved before activation so a
partial activation failure can still be cleaned up. Existing HDR stays enabled.
Failed restoration retains managed ownership for a future launch to retry.

Each lease record identifies its wrapper and direct child using PID plus Linux
process start time. A record remains live while either process is live; PID reuse
and zombie processes do not retain ownership. Older wrapper-only records are
accepted and upgraded when read. This transition cannot recover children omitted
by an older running wrapper; finish old sessions before updating.

The supervisor creates a child behind a pipe gate. The lease persists the child's
identity before the supervisor opens the gate, then the child executes the command
with the same PID and start time. If the wrapper dies or registration fails before
opening the gate, EOF makes the helper exit without executing the command. This
closes the spawn-to-registration race without coupling supervision to HDR state.
No intermediate shell or process-tree discovery is involved.

If a wrapper is killed after execution begins, later launches retain its child's
lease until that child exits. Cleanup is deferred until another launch releases
the last live lease; there is no background recovery service. Signals INT, TERM,
and HUP are forwarded to the direct child and cleanup waits for it. Detached
children/grandchildren, manual HDR ownership changes, SIGKILL cleanup, and host
crash cleanup remain outside this direct-child contract. See
[verification and limitations](README.md#verification-and-limitations).
