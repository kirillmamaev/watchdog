#!/usr/bin/env bash
# Deploy the watchdog from this repo to the Pi over SSH.
# Usage: scripts/deploy.sh            (host and screen come from watchdog.local.env
#                                      in the repo root, else watchdog.lan and yes)
#        WATCHDOG_HOST=192.168.1.50 scripts/deploy.sh
# Exit codes: 0 deployed, 3 first install (the Pi's settings file was just
# created from the example and needs the bot token and user ID; the bot isn't
# started), anything else a failure. setup.sh relies on 3, and sets
# WATCHDOG_FROM_SETUP=1 so the first-install message says what happens next.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"
read_local_env "${REPO_ROOT}/watchdog.local.env"
apply_local_defaults

HOST="${WATCHDOG_HOST}"
APP_DIR="mamaev-watchdog"
# Only yes or no goes into the remote script below.
case "${WATCHDOG_SCREEN}" in
  yes | no) SCREEN="${WATCHDOG_SCREEN}" ;;
  *) echo "WATCHDOG_SCREEN: bad value (use yes or no)" >&2; exit 1 ;;
esac
# Only yes or no goes into the remote script below.
FROM_SETUP=no
if [ "${WATCHDOG_FROM_SETUP:-}" = 1 ]; then FROM_SETUP=yes; fi

echo "==> Copying code to ${HOST}:~/${APP_DIR}/"
# A copy failure exits 1: rsync's own codes include 3, the first-install code.
rc=0
rsync -a --delete \
  --exclude '.git/' --exclude '.venv/' --exclude '.superpowers/' \
  --exclude '__pycache__/' --exclude '.pytest_cache/' --exclude '.ruff_cache/' \
  --exclude '*.egg-info/' --exclude 'tests/' --exclude 'docs/' --exclude '*.env' \
  "${REPO_ROOT}/" "${HOST}:${APP_DIR}/" || rc=$?
if [ "$rc" -ne 0 ]; then
  echo "Couldn't copy the code to ${HOST} (exit ${rc})." >&2
  exit 1
fi

echo "==> Installing and restarting on ${HOST}"
# shellcheck disable=SC2087 # expand APP_DIR locally, everything else runs remotely
ssh "${HOST}" bash -s <<REMOTE
set -euo pipefail
# A failed step exits 1, so only the first install exits 3.
trap 'echo "Failed on the Pi (exit \$?)" >&2; exit 1' ERR
APP=~/"${APP_DIR}"
SCREEN="${SCREEN}"
FROM_SETUP="${FROM_SETUP}"
CONF_DIR=~/.config/mamaev-watchdog
CONF="\${CONF_DIR}/watchdog.env"

if [ ! -x "\${APP}/.venv/bin/python" ]; then
  echo "Creating virtual environment"
  python3 -m venv --system-site-packages "\${APP}/.venv"
fi
"\${APP}/.venv/bin/pip" install --quiet --upgrade "\${APP}"

mkdir -p ~/.config/systemd/user
cp "\${APP}/deploy/mamaev-watchdog.service" ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --quiet mamaev-watchdog

# With a screen, start the eyes from the console's auto-login shell: replace
# our block in ~/.profile (everything outside the markers stays as it is).
# With no screen, remove the block and add nothing.
PROFILE=~/.profile
touch "\${PROFILE}"
EYES_BLOCK_FOUND=no
if grep -q '^# >>> mamaev-watchdog eyes >>>\$' "\${PROFILE}"; then EYES_BLOCK_FOUND=yes; fi
awk '/^# >>> mamaev-watchdog eyes >>>\$/{skip=1} !skip{print} /^# <<< mamaev-watchdog eyes <<<\$/{skip=0}' \
  "\${PROFILE}" > "\${PROFILE}.tmp"
if [ "\${SCREEN}" = yes ]; then
  cat "\${APP}/deploy/eyes-profile.sh" >> "\${PROFILE}.tmp"
fi
mv "\${PROFILE}.tmp" "\${PROFILE}"

if [ ! -f "\${CONF}" ]; then
  mkdir -p "\${CONF_DIR}"
  install -m 600 "\${APP}/deploy/watchdog.env.example" "\${CONF}"
  echo
  echo "Created \${CONF} from the example."
  if [ "\${FROM_SETUP}" = yes ]; then
    echo "Setup asks for the bot token and user ID next."
  else
    echo "Fill in ~/.config/mamaev-watchdog/watchdog.env on the Pi, then run deploy again."
  fi
  exit 3
fi
chmod 600 "\${CONF}"

systemctl --user restart mamaev-watchdog
sleep 3
echo "Service: \$(systemctl --user is-active mamaev-watchdog || true)"
journalctl --user-unit mamaev-watchdog -n 10 --no-pager

# The eyes now log to the journal (RAM); remove the old log file from the SD card.
rm -f ~/.cache/mamaev-watchdog/eyes.log ~/.cache/mamaev-watchdog/eyes.log.1

if [ "\${SCREEN}" = yes ]; then
  # The .profile loop starts the new version of the eyes.
  if pkill -TERM -f -- '-m mamaev_watchdog.eyes'; then
    echo "Eyes: restarted"
  else
    echo "Eyes: not running"
  fi
else
  # A tty1 shell that already ran the old ~/.profile keeps its loop going (and
  # restarts the eyes if they stop) until the next reboot, so don't kill them.
  if [ "\${EYES_BLOCK_FOUND}" = yes ] || pgrep -f -- '-m mamaev_watchdog.eyes' >/dev/null; then
    echo "Eyes: off after the next reboot (no screen)"
  else
    echo "Eyes: off (no screen)"
  fi
fi
REMOTE
