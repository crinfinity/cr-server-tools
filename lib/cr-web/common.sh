#!/usr/bin/env bash

# ============================================================
# CR Server Tools - Common
# Shared constants, paths, output helpers and base utilities.
# ============================================================


# ============================================================
# Application
# ============================================================

CR_WEB_APP_NAME="CR Web Manager"
CR_WEB_CONFIG_ROOT="${CR_WEB_CONFIG_ROOT:-/etc/cr-web}"
CR_WEB_SITES_DIR="${CR_WEB_SITES_DIR:-$CR_WEB_CONFIG_ROOT/sites.d}"

CR_WEB_INSTALL_ROOT="${CR_WEB_INSTALL_ROOT:-/usr/local}"

CR_WEB_BIN_DIR="${CR_WEB_BIN_DIR:-$CR_WEB_INSTALL_ROOT/sbin}"
CR_WEB_BIN_PATH="${CR_WEB_BIN_PATH:-$CR_WEB_BIN_DIR/cr-web}"

CR_WEB_LIB_DIR="${CR_WEB_LIB_DIR:-$CR_WEB_INSTALL_ROOT/lib/cr-web}"
CR_WEB_SHARE_DIR="${CR_WEB_SHARE_DIR:-$CR_WEB_INSTALL_ROOT/share/cr-server-tools}"


# ============================================================
# Version
#
# Source repository:
#   <repo>/VERSION
#
# Installed server:
#   /usr/local/share/cr-server-tools/VERSION
# ============================================================

cr_web_version_is_valid() {
    local version="$1"

    [[ "$version" =~ ^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$ ]]
}


cr_web_resolve_version_file() {
    if [[ -n "${CR_WEB_SOURCE_ROOT:-}" ]] \
        && [[ -f "$CR_WEB_SOURCE_ROOT/VERSION" ]]
    then
        printf '%s\n' "$CR_WEB_SOURCE_ROOT/VERSION"
        return 0
    fi

    if [[ -f "$CR_WEB_SHARE_DIR/VERSION" ]]; then
        printf '%s\n' "$CR_WEB_SHARE_DIR/VERSION"
        return 0
    fi

    return 1
}


cr_web_version() {
    local version_file

    version_file="$(cr_web_resolve_version_file 2>/dev/null || true)"

    if [[ -z "$version_file" ]]; then
        printf '%s\n' "unknown"
        return 0
    fi

    local version
    version="$(tr -d '\r\n' < "$version_file")"

    if [[ -z "$version" ]]; then
        printf '%s\n' "unknown"
    else
        printf '%s\n' "$version"
    fi
}


# ============================================================
# Output
# ============================================================

cr_web_info() {
    printf '[INFO] %s\n' "$*"
}


cr_web_pass() {
    printf '[PASS] %s\n' "$*"
}


cr_web_warn() {
    printf '[WARN] %s\n' "$*" >&2
}


cr_web_fail() {
    printf '[FAIL] %s\n' "$*" >&2
}


cr_web_die() {
    cr_web_fail "$*"
    exit 1
}


cr_web_hr() {
    printf '%s\n' \
        '------------------------------------------------------------'
}


cr_web_header() {
    local title="${1:-$CR_WEB_APP_NAME}"

    printf '%s\n' \
        '============================================================'

    printf ' %s\n' "$title"

    printf '%s\n' \
        '============================================================'
}


cr_web_clear() {
    if [[ -t 1 ]]; then
        clear
    fi
}


cr_web_pause() {
    echo

    if [[ -t 0 ]]; then
        read -rp "Press Enter to continue..."
    fi
}


# ============================================================
# User / privilege helpers
# ============================================================

cr_web_is_root() {
    [[ "${EUID:-$(id -u)}" -eq 0 ]]
}


cr_web_require_root() {
    if ! cr_web_is_root; then
        cr_web_die "This action must be run as root."
    fi
}


cr_web_user_exists() {
    local user="$1"

    id "$user" >/dev/null 2>&1
}


cr_web_user_home() {
    local user="$1"

    getent passwd "$user" 2>/dev/null \
        | cut -d: -f6
}


cr_web_user_group() {
    local user="$1"

    id -gn "$user" 2>/dev/null
}


# ============================================================
# Command helpers
# ============================================================

cr_web_command_exists() {
    command -v "$1" >/dev/null 2>&1
}


cr_web_command_path() {
    command -v "$1" 2>/dev/null || true
}


cr_web_require_command() {
    local command_name="$1"

    if ! cr_web_command_exists "$command_name"; then
        cr_web_fail "Required command not found: $command_name"
        return 1
    fi

    return 0
}


# ============================================================
# String / value helpers
# ============================================================

cr_web_trim_cr() {
    printf '%s' "${1//$'\r'/}"
}


cr_web_major_version() {
    local value="$1"

    sed -E \
        's/^[^0-9]*([0-9]+).*/\1/' \
        <<<"$value"
}


cr_web_is_yes() {
    case "${1,,}" in
        y|yes)
            return 0
            ;;
        *)
            return 1
            ;;
    esac
}


# ============================================================
# Filesystem helpers
# ============================================================

cr_web_ensure_directory() {
    local path="$1"
    local mode="${2:-755}"
    local owner="${3:-}"
    local group="${4:-}"

    if [[ ! -d "$path" ]]; then
        mkdir -p -- "$path" || return 1
    fi

    chmod "$mode" -- "$path" || return 1

    if [[ -n "$owner" || -n "$group" ]]; then
        if [[ -z "$owner" || -z "$group" ]]; then
            cr_web_fail                 "Both owner and group are required when enforcing ownership."
            return 1
        fi

        chown "$owner:$group" -- "$path" || return 1
    fi

    return 0
}


cr_web_realpath_safe() {
    local path="$1"

    if cr_web_command_exists realpath; then
        realpath "$path" 2>/dev/null || printf '%s\n' "$path"
    else
        printf '%s\n' "$path"
    fi
}


# ============================================================
# Runtime information
# ============================================================

cr_web_print_runtime_info() {
    cr_web_header "$CR_WEB_APP_NAME"

    echo
    printf ' Version    : %s\n' "$(cr_web_version)"
    printf ' Config     : %s\n' "$CR_WEB_CONFIG_ROOT"
    printf ' Sites      : %s\n' "$CR_WEB_SITES_DIR"
    printf ' Libraries  : %s\n' "${CR_WEB_LIB_DIR:-unknown}"
}
