# Flightdeck for macOS

From this directory, run `./make-app.sh` on macOS 14 or later with the Command
Line Tools and Python 3.9 or later installed. The script prints the path to an
ad-hoc signed `Flightdeck.app`. Open the bundle or drag it to Applications.

The app starts its own backend on an available loopback port. Closing its
window quits the app and stops that process. Its View menu offers **⌘+**,
**⌘−**, and **⌘0**. GitHub evidence links open in your default browser.

The timeline reads local T3 Code and CLIO data and can enrich it from the local
Rebalance database. An enrolled Git Pulse fleet device enables favorites and
story writes. Flightdeck reads the existing collector configuration and writes
the same files under `devices/<device-id>/flightdeck/` using the shared lock.
The existing fleet collector handles publishing.

Haiku generation runs the installed, signed-in Claude Code CLI on demand.
Claude Code handles authentication. Flightdeck stores only the generated
summary and its arc metadata. Existing archived summaries remain readable.

The app checks standard per-user and Homebrew binary paths. For a launch from
a development environment, `FLIGHTDECK_PYTHON` can specify an absolute Python
executable and the existing `FLIGHTDECK_*` source overrides still apply.
