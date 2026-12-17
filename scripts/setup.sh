#!/usr/bin/env bash
# Set up the watchdog Pi from your computer: asks the questions, saves the
# answers in watchdog.local.env (no secrets), sets up the Pi, deploys, asks for
# the bot token and user ID if the Pi has none yet, and offers the camera tool.
# Safe to run again: your saved answers are the defaults.
# Usage: scripts/setup.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
LOCAL_ENV="${REPO_ROOT}/watchdog.local.env"
# Expanded on the Pi, not here.
# shellcheck disable=SC2088
PI_PYTHON='~/mamaev-watchdog/.venv/bin/python'
MAX_CREDENTIAL_TRIES=3
# shellcheck source=lib/common.sh
source "${SCRIPT_DIR}/lib/common.sh"

# A signal may arrive during the hidden token prompt: turn echo back on.
restore_echo() {
    if [ -t 0 ]; then stty echo 2>/dev/null || true; fi
}
stopped() {
    printf '\nSetup stopped.\n' >&2
    exit "$1"
}
trap restore_echo EXIT
trap 'stopped 130' INT
trap 'stopped 143' TERM
trap 'stopped 129' HUP

die() {
    echo "$*" >&2
    exit 1
}

# read_answer VAR: read one line into VAR. Stops at the end of input.
read_answer() {
    local line
    if ! IFS= read -r line; then
        echo
        die "No answer (end of input). Setup stopped."
    fi
    printf -v "$1" '%s' "$line"
}

# ask VAR QUESTION CHECK HINT: ask with VAR's value as the default, until CHECK
# accepts the answer. The answer goes into VAR.
ask() {
    local var="$1" question="$2" check="$3" hint="$4" answer
    while true; do
        printf '%s [%s]: ' "$question" "${!var}"
        read_answer answer
        [ -n "$answer" ] || answer="${!var}"
        if "$check" "$answer"; then
            printf -v "$var" '%s' "$answer"
            return 0
        fi
        echo "'${answer}' is not a valid answer: ${hint}."
    done
}

# ask_yes_no VAR QUESTION: VAR's yes or no is the default. With any other
# value there is no default and an answer is needed.
ask_yes_no() {
    local var="$1" question="$2" answer brackets
    case "${!var}" in
        yes) brackets="[Y/n]" ;;
        no) brackets="[y/N]" ;;
        *) brackets="[y/n]" ;;
    esac
    while true; do
        printf '%s %s: ' "$question" "$brackets"
        read_answer answer
        case "$answer" in
            "") [ "$brackets" = "[y/n]" ] || return 0 ;;
            [Yy] | [Yy][Ee][Ss]) printf -v "$var" yes; return 0 ;;
            [Nn] | [Nn][Oo]) printf -v "$var" no; return 0 ;;
        esac
        echo "Please answer y or n."
    done
}

valid_rotate() {
    case "$1" in 0 | 90 | 180 | 270) return 0 ;; esac
    return 1
}

valid_mode() {
    valid_setting_value "$1" || return 1
    local rc=0
    eyes_fit "$1" 0 8x16 >/dev/null 2>&1 || rc=$?
    [ "$rc" -ne 2 ]
}

valid_font_size() {
    valid_setting_value "$1" || return 1
    local rc=0
    eyes_fit 1280x720 0 "$1" >/dev/null 2>&1 || rc=$?
    [ "$rc" -ne 2 ]
}

valid_user_id() {
    case "$1" in
        "" | *[!0-9]* | 0*) return 1 ;;
    esac
    return 0
}

ask_host() {
    ask WATCHDOG_HOST "Pi address" valid_host \
        "use a host name or address, like watchdog.lan or 192.168.1.50"
    if ! ssh -n -o BatchMode=yes -o ConnectTimeout=10 "${WATCHDOG_HOST}" true; then
        echo >&2
        echo "Can't connect to ${WATCHDOG_HOST} over SSH with a key." >&2
        die "Set up the SSH key first: see \"SSH key\" in the Quick start of README.md."
    fi
}

ask_screen() {
    local size rc
    ask_yes_no WATCHDOG_SCREEN "Is there a screen on the Pi?"
    if [ "${WATCHDOG_SCREEN}" = no ]; then
        reset_bad_display_values
        return 0
    fi
    local safe="letters, digits and @ x . _ - only"
    while true; do
        ask WATCHDOG_DISPLAY_CONNECTOR "Screen connector" valid_setting_value "$safe"
        ask WATCHDOG_DISPLAY_MODE "Screen resolution and refresh" valid_mode \
            "use WIDTHxHEIGHT@RATE, like 1280x720@60"
        ask WATCHDOG_DISPLAY_ROTATE "Screen rotation" valid_rotate "use 0, 90, 180 or 270"
        ask WATCHDOG_CONSOLE_FONTFACE "Console font face" valid_setting_value "$safe"
        ask WATCHDOG_CONSOLE_FONTSIZE "Console font size" valid_font_size \
            "use WIDTHxHEIGHT, like 16x32"
        rc=0
        size="$(eyes_fit "${WATCHDOG_DISPLAY_MODE}" "${WATCHDOG_DISPLAY_ROTATE}" \
            "${WATCHDOG_CONSOLE_FONTSIZE}")" || rc=$?
        if [ "$rc" -eq 0 ]; then
            echo "The eyes fit: the console has ${size} characters."
            return 0
        fi
        echo "The eyes need at least 77x17 characters, but this screen gives ${size}."
        echo "Try a smaller font size, like 8x16, or another resolution."
    done
}

# With no screen the display settings aren't asked, but they are still saved
# and sent to setup-pi.sh: put the default back for any that isn't valid.
reset_bad_display_values() {
    local name check
    for name in WATCHDOG_DISPLAY_CONNECTOR:valid_setting_value WATCHDOG_DISPLAY_MODE:valid_mode \
        WATCHDOG_DISPLAY_ROTATE:valid_rotate WATCHDOG_CONSOLE_FONTFACE:valid_setting_value \
        WATCHDOG_CONSOLE_FONTSIZE:valid_font_size; do
        check="${name#*:}"
        name="${name%%:*}"
        if ! "$check" "${!name}"; then
            unset "$name"
            apply_local_defaults
            echo "${name} was not valid, so it's back to its default: ${!name}."
        fi
    done
}

save_answers() {
    write_local_env "${LOCAL_ENV}"
    echo "Saved to watchdog.local.env:"
    grep -v '^#' "${LOCAL_ENV}" | sed 's/^/  /'
}

run_setup_pi() {
    local remote
    echo "==> Setting up the Pi (type your Pi password for sudo when asked)"
    local rc=0
    scp -q "${SCRIPT_DIR}/setup-pi.sh" "${WATCHDOG_HOST}:setup-pi.sh" || rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "Couldn't copy setup-pi.sh to ${WATCHDOG_HOST} (exit ${rc})." >&2
        exit "$rc"
    fi
    remote="sudo env SCREEN=$(printf %q "${WATCHDOG_SCREEN}")"
    remote+=" DISPLAY_CONNECTOR=$(printf %q "${WATCHDOG_DISPLAY_CONNECTOR}")"
    remote+=" DISPLAY_MODE=$(printf %q "${WATCHDOG_DISPLAY_MODE}")"
    remote+=" DISPLAY_ROTATE=$(printf %q "${WATCHDOG_DISPLAY_ROTATE}")"
    remote+=" CONSOLE_FONTFACE=$(printf %q "${WATCHDOG_CONSOLE_FONTFACE}")"
    remote+=" CONSOLE_FONTSIZE=$(printf %q "${WATCHDOG_CONSOLE_FONTSIZE}")"
    remote+=" bash ~/setup-pi.sh; rc=\$?; rm -f ~/setup-pi.sh; exit \$rc"
    ssh -t "${WATCHDOG_HOST}" "$remote" || rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "setup-pi.sh failed on the Pi (exit ${rc})." >&2
        exit "$rc"
    fi
}

# Deploy's exit code for a first install: it made the Pi's settings file, which
# needs the bot token and user ID.
DEPLOY_FIRST_INSTALL=3

# run_deploy ALLOWED: run deploy.sh; exit codes other than 0 and ALLOWED stop
# setup. The exit code is left in DEPLOY_RC.
DEPLOY_RC=0
run_deploy() {
    DEPLOY_RC=0
    WATCHDOG_FROM_SETUP=1 bash "${SCRIPT_DIR}/deploy.sh" || DEPLOY_RC=$?
    if [ "${DEPLOY_RC}" -ne 0 ] && [ "${DEPLOY_RC}" -ne "$1" ]; then
        die "Deploy failed (exit ${DEPLOY_RC})."
    fi
}

credentials_set() {
    local rc=0
    ssh -n "${WATCHDOG_HOST}" "${PI_PYTHON} -m mamaev_watchdog.credentials --check" || rc=$?
    case "$rc" in
        0) return 0 ;;
        1) return 1 ;;
    esac
    die "Couldn't check the bot settings on the Pi (exit ${rc})."
}

# Send the user ID and the token over SSH stdin: never in a command line,
# never printed, never on this computer's disk.
ask_credentials() {
    local user_id="" token="" try=1 rc
    echo "The Pi has no bot token or user ID yet."
    while true; do
        ask_user_id_into user_id
        while true; do
            printf 'Bot token from @BotFather (hidden): '
            if ! IFS= read -rs token; then
                echo
                die "No answer (end of input). Setup stopped."
            fi
            echo
            [ -z "$token" ] || break
            echo "The token can't be blank."
        done
        rc=0
        printf '%s\n%s\n' "$user_id" "$token" |
            ssh "${WATCHDOG_HOST}" "${PI_PYTHON} -m mamaev_watchdog.credentials" || rc=$?
        token=""
        unset token
        [ "$rc" -eq 0 ] && return 0
        [ "$rc" -eq 2 ] || die "Couldn't save the bot token and user ID (exit ${rc})."
        if [ "$try" -ge "${MAX_CREDENTIAL_TRIES}" ]; then
            die "The Pi rejected the user ID or token ${MAX_CREDENTIAL_TRIES} times. Setup stopped."
        fi
        try=$((try + 1))
        echo "Please try again."
    done
}

ask_user_id_into() {
    local answer
    while true; do
        printf 'Your Telegram user ID: '
        read_answer answer
        if valid_user_id "$answer"; then
            printf -v "$1" '%s' "$answer"
            return 0
        fi
        echo "The user ID is a positive whole number, like 123456789."
    done
}

# offer_camera_setup DEFAULT: DEFAULT is yes or no. The tool stops the bot
# while it runs, so a re-run defaults to no.
offer_camera_setup() {
    local camera="$1"
    ask_yes_no camera "Set up the camera now?"
    [ "$camera" = yes ] || return 0
    local rc=0
    ssh -t "${WATCHDOG_HOST}" "${PI_PYTHON} -m mamaev_watchdog.camera_setup" || rc=$?
    if [ "$rc" -ne 0 ]; then
        echo "The camera tool stopped (exit ${rc}). Run setup again to retry it."
    fi
}

main() {
    read_local_env "${LOCAL_ENV}"
    apply_local_defaults
    ask_host
    ask_screen
    save_answers
    run_setup_pi
    run_deploy "${DEPLOY_FIRST_INSTALL}"
    # The settings file may exist without the token or user ID (say, deploy.sh
    # ran on its own first), so check unless deploy just made it.
    local camera_default=no
    if [ "${DEPLOY_RC}" -eq "${DEPLOY_FIRST_INSTALL}" ] || ! credentials_set; then
        ask_credentials
        run_deploy 0
        camera_default=yes
    fi
    offer_camera_setup "${camera_default}"
    echo
    echo "Done. Send /status to your bot in Telegram."
}

main "$@"
