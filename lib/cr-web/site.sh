#!/usr/bin/env bash

# ============================================================
# CR Server Tools - Site
# Website configuration loading and validation.
# ============================================================


# ============================================================
# Defaults
# ============================================================

cr_web_site_reset() {
    SITE_CONFIG_VERSION="1"

    SITE_ID=""
    NAME=""
    DOMAIN=""
    WEB_USER=""

    SITE_ROOT=""
    REPO_DIR=""

    GIT_REMOTE="origin"
    GIT_BRANCH="main"
    GIT_REMOTE_URL=""
    GIT_HOST="github.com"
    GIT_SSH_USER="git"

    DEPLOY_KEY=""

    NODE_MAJOR="22"
    NPM_MAJOR="10"

    PACKAGE_MANAGER="npm"
    INSTALL_COMMAND="npm ci"
    BUILD_COMMAND="npm run build"

    BUILD_DIR="assets/dist"
    BUILD_MARKER=""

    CR_WEB_CURRENT_SITE_FILE=""
}


# ============================================================
# Validation
# ============================================================

cr_web_site_validate_npm_command() {
    local command="$1"
    local type="$2"

    case "$type" in
        install)
            [[ "$command" =~ ^npm[[:space:]]+ci([[:space:]]+[A-Za-z0-9@%_+=:,./-]+)*$ ]]
            ;;

        build)
            [[ "$command" =~ ^npm[[:space:]]+run[[:space:]]+[A-Za-z0-9:_-]+([[:space:]]+[A-Za-z0-9@%_+=:,./-]+)*$ ]]
            ;;

        *)
            return 1
            ;;
    esac
}


cr_web_site_validate() {
    local rc=0
    local field
    local required_fields=(
        SITE_ID
        NAME
        DOMAIN
        WEB_USER
        SITE_ROOT
        REPO_DIR
        GIT_REMOTE
        GIT_BRANCH
        NODE_MAJOR
        NPM_MAJOR
        PACKAGE_MANAGER
        INSTALL_COMMAND
        BUILD_COMMAND
        BUILD_DIR
    )

    for field in "${required_fields[@]}"; do
        if [[ -z "${!field:-}" ]]; then
            cr_web_fail "Missing site config field: $field"
            rc=1
        fi
    done

    if [[ -n "$SITE_ID" ]] \
        && [[ ! "$SITE_ID" =~ ^[a-z0-9][a-z0-9._-]*$ ]]
    then
        cr_web_fail "Invalid SITE_ID: $SITE_ID"
        cr_web_info "Allowed: lowercase letters, numbers, dot, underscore, hyphen."
        rc=1
    fi

    if [[ -n "$SITE_ROOT" && "$SITE_ROOT" != /* ]]; then
        cr_web_fail "SITE_ROOT must be an absolute path: $SITE_ROOT"
        rc=1
    fi

    if [[ -n "$REPO_DIR" && "$REPO_DIR" != /* ]]; then
        cr_web_fail "REPO_DIR must be an absolute path: $REPO_DIR"
        rc=1
    fi

    if [[ -n "$DOMAIN" && "$DOMAIN" =~ [[:space:]] ]]; then
        cr_web_fail "DOMAIN must not contain spaces: $DOMAIN"
        rc=1
    fi

    if [[ "$PACKAGE_MANAGER" != "npm" ]]; then
        cr_web_fail             "Unsupported PACKAGE_MANAGER in v1: $PACKAGE_MANAGER"
        rc=1
    else
        if ! cr_web_site_validate_npm_command             "$INSTALL_COMMAND"             install
        then
            cr_web_fail                 "Unsafe or unsupported INSTALL_COMMAND: $INSTALL_COMMAND"
            cr_web_info                 "Allowed form: npm ci [safe arguments]"
            rc=1
        fi

        if ! cr_web_site_validate_npm_command             "$BUILD_COMMAND"             build
        then
            cr_web_fail                 "Unsafe or unsupported BUILD_COMMAND: $BUILD_COMMAND"
            cr_web_info                 "Allowed form: npm run <script> [safe arguments]"
            rc=1
        fi
    fi

    if [[ -n "$BUILD_DIR" ]]; then
        if [[ "$BUILD_DIR" == /* ]]; then
            cr_web_fail                 "BUILD_DIR must be relative to REPO_DIR: $BUILD_DIR"
            rc=1
        fi

        if [[ "$BUILD_DIR" == ".."             || "$BUILD_DIR" == ../*             || "$BUILD_DIR" == */../*             || "$BUILD_DIR" == */.. ]]
        then
            cr_web_fail                 "BUILD_DIR must not escape REPO_DIR: $BUILD_DIR"
            rc=1
        fi
    fi

    if [[ -n "${BUILD_MARKER:-}" ]]; then
        if [[ "$BUILD_MARKER" == /* ]]; then
            cr_web_fail                 "BUILD_MARKER must be relative to REPO_DIR: $BUILD_MARKER"
            rc=1
        fi

        if [[ "$BUILD_MARKER" == ".."             || "$BUILD_MARKER" == ../*             || "$BUILD_MARKER" == */../*             || "$BUILD_MARKER" == */.. ]]
        then
            cr_web_fail                 "BUILD_MARKER must not escape REPO_DIR: $BUILD_MARKER"
            rc=1
        fi
    fi

    if [[ "$SITE_CONFIG_VERSION" != "1" ]]; then
        cr_web_fail "Unsupported SITE_CONFIG_VERSION: $SITE_CONFIG_VERSION"
        rc=1
    fi

    return "$rc"
}


# ============================================================
# Strict site config parser
#
# Site configs are DATA files, not shell scripts.
#
# Accepted syntax:
#
#   KEY="value"
#
# Blank lines and lines beginning with # are ignored.
# Unknown keys, duplicate keys and executable shell syntax
# are rejected.
# ============================================================

cr_web_site_key_allowed() {
    case "$1" in
        SITE_CONFIG_VERSION|\
        SITE_ID|\
        NAME|\
        DOMAIN|\
        WEB_USER|\
        SITE_ROOT|\
        REPO_DIR|\
        GIT_REMOTE|\
        GIT_BRANCH|\
        GIT_REMOTE_URL|\
        GIT_HOST|\
        GIT_SSH_USER|\
        DEPLOY_KEY|\
        NODE_MAJOR|\
        NPM_MAJOR|\
        PACKAGE_MANAGER|\
        INSTALL_COMMAND|\
        BUILD_COMMAND|\
        BUILD_DIR|\
        BUILD_MARKER)
            return 0
            ;;

        *)
            return 1
            ;;
    esac
}


cr_web_site_decode_config_value() {
    local raw="$1"
    local inner
    local output=""
    local char
    local next
    local i

    if (( ${#raw} < 2 )) \
        || [[ "${raw:0:1}" != '"' ]] \
        || [[ "${raw: -1}" != '"' ]]
    then
        cr_web_fail \
            "Config values must use double quotes."
        return 1
    fi

    inner="${raw:1:${#raw}-2}"

    for ((i = 0; i < ${#inner}; i++)); do
        char="${inner:i:1}"

        if [[ "$char" != '\' ]]; then
            output+="$char"
            continue
        fi

        ((i += 1))

        if (( i >= ${#inner} )); then
            cr_web_fail \
                "Invalid trailing backslash in config value."
            return 1
        fi

        next="${inner:i:1}"

        case "$next" in
            '\'|'"')
                output+="$next"
                ;;

            *)
                # Preserve unknown escapes literally.
                output+="\\$next"
                ;;
        esac
    done

    printf '%s' "$output"
}


cr_web_site_parse_file() {
    local config_file="$1"
    local line
    local key
    local raw
    local value
    local line_number=0

    declare -A seen_keys=()

    if [[ ! -f "$config_file" ]]; then
        cr_web_fail "Site config not found: $config_file"
        return 1
    fi

    while IFS= read -r line || [[ -n "$line" ]]; do
        ((line_number += 1))

        line="$(cr_web_trim_cr "$line")"

        # Blank line.
        if [[ "$line" =~ ^[[:space:]]*$ ]]; then
            continue
        fi

        # Comment.
        if [[ "$line" =~ ^[[:space:]]*# ]]; then
            continue
        fi

        if [[ ! "$line" =~ ^([A-Z][A-Z0-9_]*)=(.*)$ ]]; then
            cr_web_fail \
                "Invalid config syntax at $config_file:$line_number"
            cr_web_info "$line"
            return 1
        fi

        key="${BASH_REMATCH[1]}"
        raw="${BASH_REMATCH[2]}"

        if ! cr_web_site_key_allowed "$key"; then
            cr_web_fail \
                "Unknown site config key at $config_file:$line_number: $key"
            return 1
        fi

        if [[ -n "${seen_keys[$key]+x}" ]]; then
            cr_web_fail \
                "Duplicate site config key at $config_file:$line_number: $key"
            return 1
        fi

        value="$(
            cr_web_site_decode_config_value "$raw"
        )" || {
            cr_web_fail \
                "Invalid value at $config_file:$line_number"
            return 1
        }

        printf -v "$key" '%s' "$value"
        seen_keys["$key"]=1

    done < "$config_file"

    return 0
}


# ============================================================
# Load
# ============================================================

cr_web_site_load() {
    local config_file="$1"

    cr_web_site_reset

    if [[ ! -f "$config_file" ]]; then
        cr_web_fail "Site config not found: $config_file"
        return 1
    fi

    CR_WEB_CURRENT_SITE_FILE="$config_file"

    if ! cr_web_site_parse_file "$config_file"; then
        cr_web_fail "Unable to parse site config: $config_file"
        return 1
    fi

    if ! cr_web_site_validate; then
        cr_web_fail "Invalid site config: $config_file"
        return 1
    fi

    return 0
}


# ============================================================
# Site list
# ============================================================

cr_web_site_files() {
    if [[ ! -d "$CR_WEB_SITES_DIR" ]]; then
        return 0
    fi

    find "$CR_WEB_SITES_DIR" \
        -maxdepth 1 \
        -type f \
        -name '*.conf' \
        -print \
        | sort
}


cr_web_site_count() {
    local count=0

    while IFS= read -r _; do
        ((count += 1))
    done < <(cr_web_site_files)

    printf '%s\n' "$count"
}


cr_web_site_label() {
    local config_file="$1"
    local label

    label="$(
        (
            cr_web_site_reset

            if cr_web_site_parse_file                 "$config_file" >/dev/null 2>&1
            then
                printf '%s' "${NAME:-}"
            fi
        )
    )"

    if [[ -n "$label" ]]; then
        printf '%s\n' "$label"
    else
        basename "$config_file" .conf
    fi
}


# ============================================================
# Site config path safety
# ============================================================

cr_web_site_validate_config_path() {
    local config_file="$1"
    local sites_root
    local config_path

    if [[ -z "$config_file" ]]; then
        cr_web_fail "Site config path is empty."
        return 1
    fi

    if ! cr_web_command_exists realpath; then
        cr_web_fail "Required command not found: realpath"
        return 1
    fi

    sites_root="$(realpath -m -- "$CR_WEB_SITES_DIR")" || {
        cr_web_fail \
            "Unable to resolve site config directory: $CR_WEB_SITES_DIR"
        return 1
    }

    config_path="$(realpath -m -- "$config_file")" || {
        cr_web_fail "Unable to resolve site config path: $config_file"
        return 1
    }

    case "$config_path" in
        "$sites_root"/*.conf)
            ;;
        *)
            cr_web_fail "Unsafe site config path:"
            cr_web_info "$config_path"
            cr_web_info \
                "Site configs must remain under: $sites_root"
            return 1
            ;;
    esac

    if [[ "$(dirname -- "$config_path")" != "$sites_root" ]]; then
        cr_web_fail \
            "Nested site config paths are not allowed: $config_path"
        return 1
    fi

    printf '%s\n' "$config_path"
    return 0
}


# ============================================================
# Runtime information
# ============================================================

cr_web_site_print_info() {
    cr_web_header "$NAME"

    echo
    printf ' Site ID    : %s\n' "$SITE_ID"
    printf ' Domain     : %s\n' "$DOMAIN"
    printf ' Web user   : %s\n' "$WEB_USER"
    printf ' Site root  : %s\n' "$SITE_ROOT"
    printf ' Repository : %s\n' "$REPO_DIR"
    printf ' Branch     : %s/%s\n' "$GIT_REMOTE" "$GIT_BRANCH"
    printf ' Node/npm   : %s / %s\n' "$NODE_MAJOR" "$NPM_MAJOR"
    printf ' Build      : %s\n' "$BUILD_COMMAND"
    printf ' Build dir  : %s\n' "$BUILD_DIR"
}
