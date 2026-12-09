#!/usr/bin/env bash
# scripts/settings-apply.sh: apply the install-time settings the Cockpit settings page changed.
#
# The settings engine (scripts/settings.py -> scripts/lib/woow_app_settings.py, fields in
# config/settings.json) has already written ~/.config/woow-cf-tunnel/woow-cf-tunnel.env and
# runs this script, as config/settings.json install.argv, inside its own transient unit
# (woow-cf-tunnel-settings-apply.service). It picks the path this package requires:
#
#   not installed yet  nothing to do: the first scripts/install.sh renders the saved values
#   tunnel running     scripts/upgrade.sh: install.sh never restarts a running tunnel, so the
#                      restart runs in upgrade.sh's own detached `systemd-run --user` watchdog
#                      (gate, soak, automatic rollback), which outlives this unit. This script
#                      follows it to the result, so the settings page shows the real outcome.
#   tunnel stopped     scripts/install.sh --no-start: the new unit files are installed and read
#                      at the next start. A tunnel the owner stopped stays stopped.
#
#   scripts/settings-apply.sh     (no options; by hand it does the same as from the page)
# shellcheck source-path=SCRIPTDIR
set -euo pipefail
HERE=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)
UNIT=woow-cf-tunnel.service
QDIR=${QL_QUADLET_DIR:-$HOME/.config/containers/systemd}

say() { printf 'settings-apply: %s\n' "$*"; }

(($# == 0)) || { say "takes no options (see the header of $0)" >&2; exit 64; }

if [[ ! -f $QDIR/woow-cf-tunnel.container ]]; then
  say "woow-cf-tunnel is not installed yet; scripts/install.sh renders the saved settings when it installs it"
  exit 0
fi

state=$(systemctl --user is-active "$UNIT" 2>/dev/null || true)
case $state in
  active | activating | reloading)
    say "$UNIT is $state: applying with scripts/upgrade.sh (the tunnel restarts for ~20-40s; automatic rollback)"
    exec "$HERE/upgrade.sh"
    ;;
  *)
    say "$UNIT is ${state:-unknown}: installing the new units without starting the tunnel"
    exec "$HERE/install.sh" --no-start
    ;;
esac
