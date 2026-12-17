#!/usr/bin/env bash
# One-time system setup for a fresh watchdog Pi. Safe to run again: steps that
# are already done report [ok] and change nothing.
#
# Run from your computer (<host> defaults to watchdog.lan):
#   scp scripts/setup-pi.sh <host>:setup-pi.sh && ssh -t <host> 'sudo bash ~/setup-pi.sh'
# To change a setting, pass it through env, for example for a Pi with no screen:
#   ssh -t <host> 'sudo env SCREEN=no bash ~/setup-pi.sh'
# Settings (all optional; the defaults are shown):
#   SCREEN=yes  DISPLAY_CONNECTOR=HDMI-A-1  DISPLAY_MODE=1280x720@60
#   DISPLAY_ROTATE=180  CONSOLE_FONTFACE=TerminusBold  CONSOLE_FONTSIZE=16x32
set -euo pipefail

# Screen settings. Change these for a different screen, or SCREEN=no for none.
SCREEN="${SCREEN:-yes}"
DISPLAY_CONNECTOR="${DISPLAY_CONNECTOR:-HDMI-A-1}"
DISPLAY_MODE="${DISPLAY_MODE:-1280x720@60}"
DISPLAY_ROTATE="${DISPLAY_ROTATE:-180}"
CONSOLE_FONTFACE="${CONSOLE_FONTFACE:-TerminusBold}"
CONSOLE_FONTSIZE="${CONSOLE_FONTSIZE:-16x32}"

# Check the values before changing anything: they go into sed expressions and
# cmdline.txt, so only safe characters are allowed.
case "${SCREEN}" in
  yes | no) ;;
  *) echo "SCREEN: bad value '${SCREEN}' (use yes or no)" >&2; exit 1 ;;
esac
case "${DISPLAY_ROTATE}" in
  0 | 90 | 180 | 270) ;;
  *) echo "DISPLAY_ROTATE: bad value '${DISPLAY_ROTATE}' (use 0, 90, 180 or 270)" >&2; exit 1 ;;
esac
for name in DISPLAY_CONNECTOR DISPLAY_MODE CONSOLE_FONTFACE CONSOLE_FONTSIZE; do
  value="${!name}"
  if [ -z "${value}" ] || [[ "${value}" == *[!A-Za-z0-9@x._-]* ]]; then
    echo "${name}: bad value '${value}' (letters, digits and @ x . _ - only)" >&2
    exit 1
  fi
done

CMDLINE="/boot/firmware/cmdline.txt"
CONSOLE_SETUP="/etc/default/console-setup"
SSHD_DROPIN="/etc/ssh/sshd_config.d/10-key-only.conf"
REBOOT_NEEDED=0

ok() { echo "[ok] $*"; }
changed() { echo "[changed] $*"; }
skip() { echo "[skip] $*"; }

if [ "${EUID}" -ne 0 ] || [ -z "${SUDO_USER:-}" ] || [ "${SUDO_USER}" = "root" ]; then
  echo "Run this with sudo as your normal user: sudo bash $0" >&2
  exit 1
fi
TARGET_USER="${SUDO_USER}"
TARGET_HOME="$(getent passwd "${TARGET_USER}" | cut -d: -f6)"

# 1. Packages
PACKAGES=(python3-picamera2 python3-venv rsync)
missing=()
for pkg in "${PACKAGES[@]}"; do
  dpkg-query -W -f='${Status}' "${pkg}" 2>/dev/null | grep -q "install ok installed" ||
    missing+=("${pkg}")
done
if [ "${#missing[@]}" -eq 0 ]; then
  ok "packages installed: ${PACKAGES[*]}"
else
  apt-get update -qq
  DEBIAN_FRONTEND=noninteractive apt-get install -y -qq --no-install-recommends "${missing[@]}"
  changed "installed: ${missing[*]}"
fi

# 2. SSH on at boot
if systemctl is-enabled --quiet ssh && systemctl is-active --quiet ssh; then
  ok "ssh enabled and running"
else
  systemctl enable --now ssh
  changed "ssh enabled and started"
fi

# 3. Key-only SSH (refuse without a key, to avoid a lockout)
KEY_ONLY_CONF="PasswordAuthentication no
KbdInteractiveAuthentication no
PubkeyAuthentication yes
PermitRootLogin no"
if [ ! -s "${TARGET_HOME}/.ssh/authorized_keys" ]; then
  skip "key-only ssh: ${TARGET_HOME}/.ssh/authorized_keys is missing or empty." \
    "Add your public key first, or you'd be locked out."
elif [ -f "${SSHD_DROPIN}" ] && [ "$(cat "${SSHD_DROPIN}")" = "${KEY_ONLY_CONF}" ]; then
  ok "key-only ssh (${SSHD_DROPIN})"
else
  printf '%s\n' "${KEY_ONLY_CONF}" >"${SSHD_DROPIN}"
  if ! sshd -t; then
    rm -f "${SSHD_DROPIN}"
    echo "sshd config test failed, removed ${SSHD_DROPIN}" >&2
    exit 1
  fi
  systemctl restart ssh
  changed "key-only ssh (${SSHD_DROPIN})"
fi

# 4. Linger: start the user's services at boot without a login
if [ "$(loginctl show-user "${TARGET_USER}" -p Linger --value 2>/dev/null)" = "yes" ]; then
  ok "linger on for ${TARGET_USER}"
else
  loginctl enable-linger "${TARGET_USER}"
  changed "linger on for ${TARGET_USER}"
fi

# 4b. Console auto-login, so the eyes start on the screen at boot
# (with no screen, turn it off instead)
AUTOLOGIN_CONF="/etc/systemd/system/getty@tty1.service.d/autologin.conf"
if [ "${SCREEN}" = "no" ]; then
  if [ -f "${AUTOLOGIN_CONF}" ]; then
    raspi-config nonint do_boot_behaviour B1
    changed "console auto-login off (no screen)"
    REBOOT_NEEDED=1
  else
    ok "console auto-login off"
  fi
elif [ -f "${AUTOLOGIN_CONF}" ]; then
  ok "console auto-login"
else
  raspi-config nonint do_boot_behaviour B2
  changed "console auto-login for ${TARGET_USER}"
  REBOOT_NEEDED=1
fi

# 4c. Fewer SD card writes: no daily man page index, package checks weekly
if systemctl is-enabled --quiet man-db.timer 2>/dev/null; then
  systemctl disable --now man-db.timer
  changed "man-db daily job turned off"
else
  ok "man-db daily job off"
fi
WEEKLY_TIMER="[Timer]
OnCalendar=
OnCalendar=weekly
RandomizedDelaySec=12h"
for timer in apt-daily apt-daily-upgrade; do
  dropin="/etc/systemd/system/${timer}.timer.d/weekly.conf"
  if [ -f "${dropin}" ] && [ "$(cat "${dropin}")" = "${WEEKLY_TIMER}" ]; then
    ok "${timer} runs weekly"
  else
    mkdir -p "$(dirname "${dropin}")"
    printf '%s\n' "${WEEKLY_TIMER}" >"${dropin}"
    systemctl daemon-reload
    systemctl restart "${timer}.timer"
    changed "${timer} runs weekly"
  fi
done

# 5. Display rotation (cmdline.txt must stay a single line)
if [ "${SCREEN}" = "no" ]; then
  skip "no screen"
else
  DESIRED_VIDEO="video=${DISPLAY_CONNECTOR}:${DISPLAY_MODE},rotate=${DISPLAY_ROTATE}"
  CURRENT_VIDEO="$(grep -o "video=${DISPLAY_CONNECTOR}:[^ ]*" "${CMDLINE}" || true)"
  if [ "${CURRENT_VIDEO}" = "${DESIRED_VIDEO}" ]; then
    ok "display ${DESIRED_VIDEO}"
  else
    cp "${CMDLINE}" "${CMDLINE}.bak"
    if [ -n "${CURRENT_VIDEO}" ]; then
      sed -i "1 s|${CURRENT_VIDEO}|${DESIRED_VIDEO}|" "${CMDLINE}"
    else
      sed -i "1 s|\$| ${DESIRED_VIDEO}|" "${CMDLINE}"
    fi
    changed "display ${DESIRED_VIDEO} (backup: ${CMDLINE}.bak)"
    REBOOT_NEEDED=1
  fi
fi

# 6. Console font
if [ "${SCREEN}" = "no" ]; then
  skip "no screen"
else
  set_console_value() { # key value: replace the line, or add it if missing
    if grep -q "^$1=" "${CONSOLE_SETUP}"; then
      sed -i "s/^$1=.*/$1=\"$2\"/" "${CONSOLE_SETUP}"
    else
      echo "$1=\"$2\"" >>"${CONSOLE_SETUP}"
    fi
  }
  if grep -q "^FONTFACE=\"${CONSOLE_FONTFACE}\"$" "${CONSOLE_SETUP}" &&
    grep -q "^FONTSIZE=\"${CONSOLE_FONTSIZE}\"$" "${CONSOLE_SETUP}"; then
    ok "console font ${CONSOLE_FONTFACE} ${CONSOLE_FONTSIZE}"
  else
    set_console_value FONTFACE "${CONSOLE_FONTFACE}"
    set_console_value FONTSIZE "${CONSOLE_FONTSIZE}"
    changed "console font ${CONSOLE_FONTFACE} ${CONSOLE_FONTSIZE}"
    REBOOT_NEEDED=1
  fi
fi

# 7. Camera check
if cameras="$(rpicam-hello --list-cameras 2>/dev/null)" && echo "${cameras}" | grep -q "^[0-9] :"; then
  ok "camera: $(echo "${cameras}" | grep "^[0-9] :" | head -1 | sed 's/^[0-9] : //')"
else
  skip "no camera found. Check the ribbon cable, then run: rpicam-hello --list-cameras"
fi

echo
if [ "${REBOOT_NEEDED}" -eq 1 ]; then
  echo "Reboot needed for display or auto-login changes: sudo reboot"
else
  echo "Done. No reboot needed."
fi
