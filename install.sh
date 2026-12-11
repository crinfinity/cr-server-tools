#!/usr/bin/env bash

set -u

# ============================================================
# CR Server Tools - Installer
# ============================================================

APP_NAME="CR Server Tools"

REPO="${CR_SERVER_TOOLS_REPO:-crinfinity/cr-server-tools}"
CHANNEL="${CR_SERVER_TOOLS_CHANNEL:-main}"

RAW_ORIGIN="${CR_SERVER_TOOLS_RAW_ORIGIN:-https://raw.githubusercontent.com}"
GIT_ORIGIN="${CR_SERVER_TOOLS_GIT_ORIGIN:-https://github.com}"

LEGACY_BASE_URL="${CR_SERVER_TOOLS_BASE_URL:-}"

SOURCE_COMMIT=""
BASE_URL=""

INSTALL_ROOT="${CR_WEB_INSTALL_ROOT:-/usr/local}"

INSTALL_BIN="${CR_WEB_BIN_DIR:-$INSTALL_ROOT/sbin}"
INSTALL_BIN_PATH="${CR_WEB_BIN_PATH:-$INSTALL_BIN/cr-web}"
INSTALL_LIB="${CR_WEB_LIB_DIR:-$INSTALL_ROOT/lib/cr-web}"
INSTALL_SHARE="${CR_WEB_SHARE_DIR:-$INSTALL_ROOT/share/cr-server-tools}"

CONFIG_ROOT="${CR_WEB_CONFIG_ROOT:-/etc/cr-web}"
SITES_DIR="${CR_WEB_SITES_DIR:-$CONFIG_ROOT/sites.d}"

INSTALL_BACKUP_BASE="${CR_WEB_BACKUP_ROOT:-/var/backups/cr-server-tools}"
INSTALL_BACKUP_ROOT=""
INSTALL_HAD_EXISTING=0

P='[PASS]'
I='[INFO]'
W='[WARN]'
F='[FAIL]'


# ============================================================
# Output
# ============================================================

info() {
    printf '%s %s\n' "$I" "$*"
}

pass() {
    printf '%s %s\n' "$P" "$*"
}

warn() {
    printf '%s %s\n' "$W" "$*" >&2
}

fail() {
    printf '%s %s\n' "$F" "$*" >&2
}

die() {
    fail "$*"
    exit 1
}

hr() {
    printf '%s\n' \
        '------------------------------------------------------------'
}

header() {
    printf '%s\n' \
        '============================================================'

    printf ' %s\n' "$APP_NAME"

    printf '%s\n' \
        '============================================================'
}


# ============================================================
# Privileges / platform
# ============================================================

require_root() {
    if [[ "${EUID:-$(id -u)}" -ne 0 ]]; then
        die "Installer must be run as root."
    fi
}


detect_platform() {
    if [[ ! -f /etc/os-release ]]; then
        die "Unable to detect Linux distribution."
    fi

    # shellcheck disable=SC1091
    source /etc/os-release

    DISTRO_ID="${ID:-unknown}"
    DISTRO_NAME="${PRETTY_NAME:-$DISTRO_ID}"

    info "Operating system: $DISTRO_NAME"

    case "$DISTRO_ID" in
        ubuntu|debian)
            PACKAGE_FAMILY="apt"
            ;;

        *)
            PACKAGE_FAMILY="unsupported"
            ;;
    esac
}


# ============================================================
# Base dependencies
# ============================================================

install_base_dependencies() {
    if [[ "$PACKAGE_FAMILY" != "apt" ]]; then
        warn "Automatic dependency installation is not supported on $DISTRO_ID."
        warn "Continuing with currently installed commands."
        return 0
    fi

    info "Checking base server tools..."

    local missing=0
    local command_name

    for command_name in \
        curl \
        git \
        ssh \
        ssh-keygen \
        sudo \
        realpath \
        python3 \
        getent
    do
        if ! command -v "$command_name" >/dev/null 2>&1; then
            missing=1
            break
        fi
    done

    if (( missing == 0 )); then
        pass "Base server tools already available"
        return 0
    fi

    info "Installing missing base server tools..."

    export DEBIAN_FRONTEND=noninteractive

    # Avoid interactive needrestart service-selection dialogs.
    export NEEDRESTART_MODE=l

    apt-get update || return 1

    apt-get install -y \
        ca-certificates \
        curl \
        git \
        openssh-client \
        sudo \
        gnupg \
        coreutils \
        python3 \
        || return 1

    pass "Base server tools installed"
}


# ============================================================
# Files included in a release
# ============================================================

resolve_remote_source() {
    local remote_url
    local result
    local commit

    if [[ -n "$LEGACY_BASE_URL" ]]; then
        fail \
            "CR_SERVER_TOOLS_BASE_URL is disabled because it bypasses commit pinning."
        info \
            "Use CR_SERVER_TOOLS_REPO and CR_SERVER_TOOLS_CHANNEL instead."
        return 1
    fi

    if [[ ! "$REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
        fail "Invalid GitHub repository slug: $REPO"
        return 1
    fi

    if [[ -z "$CHANNEL" ]]; then
        fail "Update/install channel is empty."
        return 1
    fi

    if [[ "$CHANNEL" =~ ^[0-9a-fA-F]{40}$ ]]; then
        commit="${CHANNEL,,}"
    else
        remote_url="${GIT_ORIGIN%/}/${REPO}.git"

        info "Resolving source branch:"
        info "$REPO ($CHANNEL)"

        result="$(
            git ls-remote \
                --exit-code \
                "$remote_url" \
                "refs/heads/$CHANNEL" \
                2>/dev/null
        )" || {
            fail "Unable to resolve remote branch: $CHANNEL"
            return 1
        }

        commit="${result%%$'\t'*}"
    fi

    if [[ ! "$commit" =~ ^[0-9a-fA-F]{40}$ ]]; then
        fail "Invalid resolved Git commit: $commit"
        return 1
    fi

    SOURCE_COMMIT="${commit,,}"
    BASE_URL="${RAW_ORIGIN%/}/${REPO}/${SOURCE_COMMIT}"

    pass "Source pinned to commit:"
    info "$SOURCE_COMMIT"

    return 0
}


run_pinned_remote_installer() {
    local bootstrap_root
    local bootstrap_file
    local child_rc=0

    if [[ -z "$SOURCE_COMMIT" || -z "$BASE_URL" ]]; then
        fail "Remote source must be pinned before bootstrap re-exec."
        return 1
    fi

    bootstrap_root="$(mktemp -d)" || {
        fail "Unable to create pinned-bootstrap temporary directory."
        return 1
    }

    bootstrap_file="$bootstrap_root/install.sh"

    info "Downloading installer from pinned commit:"
    info "$SOURCE_COMMIT"

    if ! curl \
        -fsSL \
        "$BASE_URL/install.sh" \
        -o "$bootstrap_file"
    then
        rm -rf -- "$bootstrap_root"
        fail "Unable to download pinned installer."
        return 1
    fi

    if ! bash -n "$bootstrap_file"; then
        rm -rf -- "$bootstrap_root"
        fail "Pinned installer failed Bash syntax validation."
        return 1
    fi

    pass "Pinned installer bootstrap validated"

    CR_SERVER_TOOLS_REPO="$REPO" \
    CR_SERVER_TOOLS_CHANNEL="$SOURCE_COMMIT" \
    CR_SERVER_TOOLS_RAW_ORIGIN="$RAW_ORIGIN" \
    CR_SERVER_TOOLS_GIT_ORIGIN="$GIT_ORIGIN" \
    CR_SERVER_TOOLS_BOOTSTRAP_COMMIT="$SOURCE_COMMIT" \
        bash "$bootstrap_file" "$@" \
        || child_rc=$?

    rm -rf -- "$bootstrap_root"

    return "$child_rc"
}


release_files() {
    cat <<'FILES'
VERSION
bin/cr-web
lib/cr-web/common.sh
lib/cr-web/site.sh
lib/cr-web/git.sh
lib/cr-web/node.sh
lib/cr-web/deploy.sh
lib/cr-web/wizard.sh
lib/cr-web/update.sh
lib/cr-web/ui.sh
lib/cr-web/jobs.sh
lib/cr-web/project.sh
lib/cr-web/project.py
lib/cr-web/service.py
lib/cr-web/service_policy.py
templates/site.conf.example
templates/node-service.example.json
FILES
}


# ============================================================
# Source resolution
#
# Modes:
#
# 1. Explicit local source:
#      CR_SERVER_TOOLS_SOURCE_ROOT=/path ./install.sh
#
# 2. Installer executed from repository:
#      ./install.sh
#
# 3. Remote bootstrap:
#      curl .../install.sh | sudo bash
# ============================================================

resolve_local_source() {
    local explicit="${CR_SERVER_TOOLS_SOURCE_ROOT:-}"

    if [[ -n "$explicit" ]]; then
        if [[ -f "$explicit/bin/cr-web" ]]; then
            printf '%s\n' "$explicit"
            return 0
        fi

        return 1
    fi

    local script_source="${BASH_SOURCE[0]:-}"
    local script_dir=""

    if [[ -n "$script_source" && -f "$script_source" ]]; then
        script_dir="$(
            cd -- "$(dirname -- "$script_source")" >/dev/null 2>&1
            pwd
        )"

        if [[ -f "$script_dir/bin/cr-web" ]] \
            && [[ -d "$script_dir/lib/cr-web" ]]
        then
            printf '%s\n' "$script_dir"
            return 0
        fi
    fi

    return 1
}


# ============================================================
# Remote download
# ============================================================

download_release() {
    local destination_root="$1"
    local relative_path
    local destination

    info "Downloading from:"
    info "$REPO ($CHANNEL)"

    while IFS= read -r relative_path; do
        [[ -n "$relative_path" ]] || continue

        destination="$destination_root/$relative_path"

        mkdir -p "$(dirname "$destination")" || return 1

        info "Downloading: $relative_path"

        if ! curl \
            -fsSL \
            "$BASE_URL/$relative_path" \
            -o "$destination"
        then
            fail "Download failed: $relative_path"
            return 1
        fi

    done < <(release_files)

    return 0
}


# ============================================================
# Source validation
# ============================================================

version_is_valid() {
    local version="$1"

    [[ "$version" =~ ^(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})\.(0|[1-9][0-9]{0,8})$ ]]
}


validate_source() {
    local source_root="$1"
    local relative_path

    info "Validating release files..."

    while IFS= read -r relative_path; do
        [[ -n "$relative_path" ]] || continue

        if [[ ! -f "$source_root/$relative_path" ]]; then
            fail "Missing release file: $relative_path"
            return 1
        fi

    done < <(release_files)

    python3 -B -c 'import ast, pathlib, sys; [ast.parse(pathlib.Path(p).read_text()) for p in sys.argv[1:]]' \
        "$source_root/lib/cr-web/service.py" "$source_root/lib/cr-web/service_policy.py" || return 1

    local scripts=(
        "bin/cr-web"
        "lib/cr-web/common.sh"
        "lib/cr-web/site.sh"
        "lib/cr-web/git.sh"
        "lib/cr-web/node.sh"
        "lib/cr-web/deploy.sh"
        "lib/cr-web/wizard.sh"
        "lib/cr-web/update.sh"
        "lib/cr-web/ui.sh"
        "lib/cr-web/jobs.sh"
        "lib/cr-web/project.sh"
    )

    local script

    for script in "${scripts[@]}"; do
        if ! bash -n "$source_root/$script"; then
            fail "Bash syntax validation failed: $script"
            return 1
        fi

        pass "Syntax: $script"
    done

    local version

    version="$(
        tr -d '\r\n' \
            < "$source_root/VERSION"
    )"

    if [[ -z "$version" ]]; then
        fail "VERSION is empty."
        return 1
    fi

    if ! version_is_valid "$version"; then
        fail "Invalid VERSION format: $version"
        info "Expected stable version format: MAJOR.MINOR.PATCH"
        return 1
    fi

    pass "Release version: $version"

    return 0
}


# ============================================================
# Backup existing installation
# ============================================================

backup_existing_installation() {
    local has_existing=0
    local backup_root

    INSTALL_BACKUP_ROOT=""
    INSTALL_HAD_EXISTING=0

    [[ -f "$INSTALL_BIN_PATH" ]] \
        && has_existing=1

    [[ -d "$INSTALL_LIB" ]] \
        && has_existing=1

    [[ -d "$INSTALL_SHARE" ]] \
        && has_existing=1

    if (( has_existing == 0 )); then
        info "No previous CR Server Tools installation detected."
        return 0
    fi

    INSTALL_HAD_EXISTING=1

    mkdir -p -- "$INSTALL_BACKUP_BASE" || {
        fail "Unable to create backup directory:"
        info "$INSTALL_BACKUP_BASE"
        return 1
    }

    backup_root="$(
        mktemp -d \
            "$INSTALL_BACKUP_BASE/$(date '+%Y%m%d-%H%M%S')-XXXXXX"
    )" || {
        fail "Unable to create unique installation backup."
        return 1
    }

    INSTALL_BACKUP_ROOT="$backup_root"

    info "Backing up existing installation..."
    info "$backup_root"

    if [[ -f "$INSTALL_BIN_PATH" ]]; then
        mkdir -p -- "$backup_root/bin" || return 1

        cp -a \
            "$INSTALL_BIN_PATH" \
            "$backup_root/bin/cr-web" \
            || return 1
    fi

    if [[ -d "$INSTALL_LIB" ]]; then
        mkdir -p -- "$backup_root/lib" || return 1

        cp -a \
            "$INSTALL_LIB" \
            "$backup_root/lib/cr-web" \
            || return 1
    fi

    if [[ -d "$INSTALL_SHARE" ]]; then
        mkdir -p -- "$backup_root/share" || return 1

        cp -a \
            "$INSTALL_SHARE" \
            "$backup_root/share/cr-server-tools" \
            || return 1
    fi

    pass "Previous installation backed up"

    return 0
}


# ============================================================
# Installation rollback
# ============================================================

remove_managed_installation() {
    rm -f -- "$INSTALL_BIN_PATH" || return 1
    rm -rf -- "$INSTALL_LIB" || return 1
    rm -rf -- "$INSTALL_SHARE" || return 1

    return 0
}


restore_previous_installation() {
    local lib_parent
    local share_parent

    if (( INSTALL_HAD_EXISTING != 1 )); then
        fail "No previous installation is available to restore."
        return 1
    fi

    if [[ -z "$INSTALL_BACKUP_ROOT" ]] \
        || [[ ! -d "$INSTALL_BACKUP_ROOT" ]]
    then
        fail "Installation backup is unavailable."
        return 1
    fi

    lib_parent="$(dirname -- "$INSTALL_LIB")"
    share_parent="$(dirname -- "$INSTALL_SHARE")"

    warn "Rolling back CR Server Tools installation..."

    if ! remove_managed_installation; then
        fail "Unable to remove partially installed files."
        return 1
    fi

    if [[ -f "$INSTALL_BACKUP_ROOT/bin/cr-web" ]]; then
        install \
            -d \
            -m 755 \
            -o root \
            -g root \
            "$INSTALL_BIN" \
            || return 1

        cp -a \
            "$INSTALL_BACKUP_ROOT/bin/cr-web" \
            "$INSTALL_BIN_PATH" \
            || return 1
    fi

    if [[ -d "$INSTALL_BACKUP_ROOT/lib/cr-web" ]]; then
        install \
            -d \
            -m 755 \
            -o root \
            -g root \
            "$lib_parent" \
            || return 1

        cp -a \
            "$INSTALL_BACKUP_ROOT/lib/cr-web" \
            "$INSTALL_LIB" \
            || return 1
    fi

    if [[ -d "$INSTALL_BACKUP_ROOT/share/cr-server-tools" ]]; then
        install \
            -d \
            -m 755 \
            -o root \
            -g root \
            "$share_parent" \
            || return 1

        cp -a \
            "$INSTALL_BACKUP_ROOT/share/cr-server-tools" \
            "$INSTALL_SHARE" \
            || return 1
    fi

    pass "Previous CR Server Tools installation restored."

    return 0
}


rollback_failed_installation() {
    if (( INSTALL_HAD_EXISTING == 1 )); then
        if restore_previous_installation; then
            pass "Installation rollback completed successfully."
            return 0
        fi

        fail "INSTALLATION ROLLBACK FAILED."

        if [[ -n "$INSTALL_BACKUP_ROOT" ]]; then
            warn "Manual recovery backup:"
            info "$INSTALL_BACKUP_ROOT"
        fi

        return 1
    fi

    warn "Removing partial fresh installation..."

    if remove_managed_installation; then
        pass "Partial fresh installation removed."
        return 0
    fi

    fail "Unable to fully remove partial installation."
    return 1
}


# ============================================================
# Install release
# ============================================================

install_release() {
    local source_root="$1"

    info "Creating installation directories..."

    install \
        -d \
        -m 755 \
        -o root \
        -g root \
        "$INSTALL_BIN" \
        "$INSTALL_LIB" \
        "$INSTALL_SHARE" \
        "$INSTALL_SHARE/templates" \
        || return 1

    install \
        -d \
        -m 700 \
        -o root \
        -g root \
        "$CONFIG_ROOT" \
        "$SITES_DIR" \
        || return 1

    info "Installing cr-web..."

    install \
        -m 755 \
        -o root \
        -g root \
        "$source_root/bin/cr-web" \
        "$INSTALL_BIN_PATH" \
        || return 1

    local module

    for module in \
        common.sh \
        site.sh \
        git.sh \
        node.sh \
        deploy.sh \
        wizard.sh \
        project.sh \
        jobs.sh \
        ui.sh \
        update.sh
    do
        install \
            -m 644 \
            -o root \
            -g root \
            "$source_root/lib/cr-web/$module" \
            "$INSTALL_LIB/$module" \
            || return 1
    done

    install -m 644 -o root -g root "$source_root/lib/cr-web/project.py" "$INSTALL_LIB/project.py" || return 1
    for module in service.py service_policy.py; do
        install -m 644 -o root -g root "$source_root/lib/cr-web/$module" "$INSTALL_LIB/$module" || return 1
    done
    install -m 644 -o root -g root "$source_root/templates/node-service.example.json" "$INSTALL_SHARE/templates/node-service.example.json" || return 1

    install \
        -m 644 \
        -o root \
        -g root \
        "$source_root/VERSION" \
        "$INSTALL_SHARE/VERSION" \
        || return 1

    install \
        -m 644 \
        -o root \
        -g root \
        "$source_root/templates/site.conf.example" \
        "$INSTALL_SHARE/templates/site.conf.example" \
        || return 1

    pass "Release files installed"

    return 0
}


# ============================================================
# Final validation
# ============================================================

validate_installation() {
    info "Validating installed CR Server Tools..."

    if [[ ! -x "$INSTALL_BIN_PATH" ]]; then
        fail "cr-web executable is missing."
        return 1
    fi

    if ! bash -n "$INSTALL_BIN_PATH"; then
        fail "Installed cr-web failed Bash syntax validation."
        return 1
    fi

    local module

    for module in \
        common.sh \
        site.sh \
        git.sh \
        node.sh \
        deploy.sh \
        wizard.sh \
        project.sh \
        jobs.sh \
        ui.sh \
        update.sh
    do
        if [[ ! -f "$INSTALL_LIB/$module" ]]; then
            fail "Installed module missing: $module"
            return 1
        fi

        if ! bash -n "$INSTALL_LIB/$module"; then
            fail "Installed module syntax failed: $module"
            return 1
        fi
    done

    [[ -f "$INSTALL_LIB/service.py" && -f "$INSTALL_LIB/service_policy.py" ]] || return 1
    python3 -B "$INSTALL_LIB/service.py" --help >/dev/null || return 1

    local installed_version

    installed_version="$("$INSTALL_BIN_PATH" --version)"

    if [[ -z "$installed_version" ]]; then
        fail "Unable to read installed version."
        return 1
    fi

    pass "Installed version: $installed_version"

    if [[ ! -d "$SITES_DIR" ]]; then
        fail "Site configuration directory missing: $SITES_DIR"
        return 1
    fi

    pass "Site configuration directory: $SITES_DIR"

    return 0
}


# ============================================================
# Main
# ============================================================

main() {
    require_root

    header

    echo

    detect_platform

    echo

    install_base_dependencies || \
        die "Unable to install required base tools."

    echo

    local source_root=""
    local temp_root=""
    local bootstrap_commit="${CR_SERVER_TOOLS_BOOTSTRAP_COMMIT:-}"

    source_root="$(resolve_local_source || true)"

    if [[ -n "$source_root" ]]; then
        info "Installation source: local repository"
        info "$source_root"
    else
        info "Installation source: remote repository"

        if ! resolve_remote_source; then
            die "Unable to pin remote installation source."
        fi

        if [[ -n "$bootstrap_commit" ]]; then
            if [[ "$bootstrap_commit" != "$SOURCE_COMMIT" ]]; then
                fail "Pinned bootstrap commit does not match resolved source."
                info "Bootstrap: $bootstrap_commit"
                info "Resolved : $SOURCE_COMMIT"
                die "Refusing inconsistent remote bootstrap."
            fi

            pass "Installer bootstrap verified at pinned commit:"
            info "$SOURCE_COMMIT"
        else
            echo
            info "Re-executing installer from immutable source..."

            if ! run_pinned_remote_installer "$@"; then
                die "Pinned remote installer failed."
            fi

            return 0
        fi

        temp_root="$(mktemp -d)" || \
            die "Unable to create temporary directory."

        source_root="$temp_root"

        if ! download_release "$source_root"; then
            rm -rf -- "$temp_root"
            die "Unable to download CR Server Tools."
        fi
    fi

    echo

    if ! validate_source "$source_root"; then
        [[ -n "$temp_root" ]] \
            && rm -rf "$temp_root"

        die "Release validation failed. Nothing was installed."
    fi

    echo

    if ! backup_existing_installation; then
        [[ -n "$temp_root" ]] \
            && rm -rf "$temp_root"

        die "Unable to back up existing installation."
    fi

    echo

    if ! install_release "$source_root"; then
        [[ -n "$temp_root" ]] \
            && rm -rf "$temp_root"

        rollback_failed_installation || true
        die "Installation failed."
    fi

    [[ -n "$temp_root" ]] \
        && rm -rf "$temp_root"

    echo

    if ! validate_installation; then
        rollback_failed_installation || true
        die "Post-install validation failed."
    fi

    echo
    hr
    pass "CR SERVER TOOLS INSTALLATION COMPLETE"
    hr

    echo
    echo "Run:"
    echo
    echo "  cr-web"
    echo
    echo "Add a website directly:"
    echo
    echo "  cr-web add"
    echo

    warn "Existing $CONFIG_ROOT site configs were preserved."
    warn "Website files and deploy keys were not modified."
}

if [[ "${CR_WEB_NO_MAIN:-0}" != "1" ]]; then
    main "$@"
fi
