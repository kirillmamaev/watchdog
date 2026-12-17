#!/bin/bash
# Shared helpers for deploy.sh and setup.sh. Source this file; it only defines
# functions. Works on macOS bash 3.2 and bash 5, and under `set -euo pipefail`.

WATCHDOG_LOCAL_KEYS="WATCHDOG_HOST WATCHDOG_SCREEN WATCHDOG_DISPLAY_CONNECTOR WATCHDOG_DISPLAY_MODE WATCHDOG_DISPLAY_ROTATE WATCHDOG_CONSOLE_FONTFACE WATCHDOG_CONSOLE_FONTSIZE"

# Read KEY=value lines from FILE into shell variables, for the known keys only,
# and only when the variable isn't already set. Never evaluates a value.
read_local_env() {
    local file="$1" line key value k
    [ -f "$file" ] || return 0
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line//$'\r'/}"
        case "$line" in
            *=*) ;;
            *) continue ;;
        esac
        key="${line%%=*}"
        value="${line#*=}"
        key="${key#"${key%%[![:space:]]*}"}"
        key="${key%"${key##*[![:space:]]}"}"
        case "$key" in
            "" | \#*) continue ;;
        esac
        value="${value#"${value%%[![:space:]]*}"}"
        value="${value%"${value##*[![:space:]]}"}"
        case "$value" in
            \"*\") value="${value#\"}"; value="${value%\"}" ;;
            \'*\') value="${value#\'}"; value="${value%\'}" ;;
        esac
        for k in $WATCHDOG_LOCAL_KEYS; do
            if [ "$k" = "$key" ]; then
                if [ -z "${!k:-}" ]; then
                    printf -v "$k" '%s' "$value"
                    export "$k"
                fi
                break
            fi
        done
    done < "$file"
    return 0
}

# Set each key that's still empty to its default.
apply_local_defaults() {
    : "${WATCHDOG_HOST:=watchdog.lan}"
    : "${WATCHDOG_SCREEN:=yes}"
    : "${WATCHDOG_DISPLAY_CONNECTOR:=HDMI-A-1}"
    : "${WATCHDOG_DISPLAY_MODE:=1280x720@60}"
    : "${WATCHDOG_DISPLAY_ROTATE:=180}"
    : "${WATCHDOG_CONSOLE_FONTFACE:=TerminusBold}"
    : "${WATCHDOG_CONSOLE_FONTSIZE:=16x32}"
    export $WATCHDOG_LOCAL_KEYS
    return 0
}

# eyes_fit MODE ROTATE FONTSIZE: print COLSxROWS. Exit 0 if the eyes fit
# (at least 77 columns and 17 rows), 1 if not, 2 on malformed input.
eyes_fit() {
    local mode="${1:-}" rotate="${2:-}" font="${3:-}" size width height fw fh tmp cols rows
    size="${mode%%@*}"
    # A refresh rate after @ is optional, but must be digits when it's there.
    case "$mode" in
        *@) echo "eyes_fit: bad display mode: $mode" >&2; return 2 ;;
        *@*[!0-9]*) echo "eyes_fit: bad display mode: $mode" >&2; return 2 ;;
    esac
    case "$size" in
        [0-9]*x[0-9]*) ;;
        *) echo "eyes_fit: bad display mode: $mode" >&2; return 2 ;;
    esac
    width="${size%%x*}"; height="${size#*x}"
    case "$width$height" in *[!0-9]*) echo "eyes_fit: bad display mode: $mode" >&2; return 2 ;; esac
    case "$font" in
        [0-9]*x[0-9]*) ;;
        *) echo "eyes_fit: bad font size: $font" >&2; return 2 ;;
    esac
    fw="${font%%x*}"; fh="${font#*x}"
    case "$fw$fh" in *[!0-9]*) echo "eyes_fit: bad font size: $font" >&2; return 2 ;; esac
    if [ "$((10#$fw))" -eq 0 ] || [ "$((10#$fh))" -eq 0 ]; then
        echo "eyes_fit: font size can't be zero: $font" >&2
        return 2
    fi
    case "$rotate" in
        0 | 180) ;;
        90 | 270) tmp="$width"; width="$height"; height="$tmp" ;;
        *) echo "eyes_fit: bad rotation: $rotate" >&2; return 2 ;;
    esac
    cols=$((10#$width / 10#$fw))
    rows=$((10#$height / 10#$fh))
    echo "${cols}x${rows}"
    if [ "$cols" -ge 77 ] && [ "$rows" -ge 17 ]; then
        return 0
    fi
    return 1
}

# Write the seven settings to FILE atomically.
write_local_env() {
    local file="$1" dir tmp
    dir="$(dirname "$file")"
    tmp="$(mktemp "$dir/.watchdog-local.XXXXXX")" || return 1
    {
        echo "# Watchdog setup choices for deploy.sh and setup.sh. No secrets here."
        echo "# This file is git-ignored."
        echo "WATCHDOG_HOST=${WATCHDOG_HOST:-}"
        echo "WATCHDOG_SCREEN=${WATCHDOG_SCREEN:-}"
        echo "WATCHDOG_DISPLAY_CONNECTOR=${WATCHDOG_DISPLAY_CONNECTOR:-}"
        echo "WATCHDOG_DISPLAY_MODE=${WATCHDOG_DISPLAY_MODE:-}"
        echo "WATCHDOG_DISPLAY_ROTATE=${WATCHDOG_DISPLAY_ROTATE:-}"
        echo "WATCHDOG_CONSOLE_FONTFACE=${WATCHDOG_CONSOLE_FONTFACE:-}"
        echo "WATCHDOG_CONSOLE_FONTSIZE=${WATCHDOG_CONSOLE_FONTSIZE:-}"
    } > "$tmp" && chmod 644 "$tmp" && mv "$tmp" "$file"
}

# valid_host VALUE: exit 0 for a host name, address or user@host that starts
# with a letter or digit (so ssh can't take it as an option) and has only
# letters, digits and . _ @ - (no ':', which scp reads as host:path; use an
# alias in ~/.ssh/config for an IPv6 address).
valid_host() {
    case "${1:-}" in
        [A-Za-z0-9]*) ;;
        *) return 1 ;;
    esac
    case "$1" in
        *[!A-Za-z0-9._@-]*) return 1 ;;
    esac
    return 0
}

# valid_setting_value VALUE: exit 0 for a non-empty display or font setting
# made of letters, digits and @ x . _ - only, as setup-pi.sh accepts.
valid_setting_value() {
    [ -n "${1:-}" ] || return 1
    case "$1" in
        *[!A-Za-z0-9@x._-]*) return 1 ;;
    esac
    return 0
}
