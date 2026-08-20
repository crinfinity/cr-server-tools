#!/usr/bin/env bash

# ============================================================
# CR Server Tools - Node
# Node.js, npm, dependencies, Vite and build operations.
# ============================================================


# ============================================================
# Run command as website user
# ============================================================

cr_web_node_run() {
    local command="$1"

    sudo -H -u "$WEB_USER" \
        env REPO_DIR="$REPO_DIR" COMMAND="$command" \
        bash -c '
            cd -- "$REPO_DIR" || exit 1

            read -r -a argv <<< "$COMMAND"

            if (( ${#argv[@]} == 0 )); then
                echo "Empty Node command." >&2
                exit 2
            fi

            "${argv[@]}"
        '
}


# ============================================================
# Versions / paths
# ============================================================

cr_web_node_version() {
    sudo -H -u "$WEB_USER" \
        bash -lc 'node -v' 2>/dev/null
}


cr_web_node_path() {
    sudo -H -u "$WEB_USER" \
        bash -lc 'command -v node' 2>/dev/null
}


cr_web_npm_version() {
    sudo -H -u "$WEB_USER" \
        bash -lc 'npm -v' 2>/dev/null
}


cr_web_npm_path() {
    sudo -H -u "$WEB_USER" \
        bash -lc 'command -v npm' 2>/dev/null
}


cr_web_vite_version() {
    sudo -H -u "$WEB_USER" \
        env REPO_DIR="$REPO_DIR" \
        bash -lc '
            cd "$REPO_DIR" || exit 1

            if [[ -x node_modules/.bin/vite ]]; then
                node_modules/.bin/vite --version
            fi
        ' 2>/dev/null
}


# ============================================================
# Node.js
# ============================================================

cr_web_node_check_node() {
    local version path detected_major

    version="$(cr_web_node_version || true)"
    path="$(cr_web_node_path || true)"

    if [[ -z "$version" ]]; then
        cr_web_fail "Node.js is not installed for user: $WEB_USER"
        return 1
    fi

    detected_major="$(cr_web_major_version "$version")"

    if [[ "$detected_major" != "$NODE_MAJOR" ]]; then
        cr_web_fail \
            "Node.js $version detected; expected major $NODE_MAJOR."
        cr_web_info "Path: ${path:-unknown}"
        return 1
    fi

    cr_web_pass "Node.js: $version"
    cr_web_info "Node path: ${path:-unknown}"

    return 0
}


# ============================================================
# npm
# ============================================================

cr_web_node_check_npm() {
    local version path detected_major

    version="$(cr_web_npm_version || true)"
    path="$(cr_web_npm_path || true)"

    if [[ -z "$version" ]]; then
        cr_web_fail "npm is not installed for user: $WEB_USER"
        return 1
    fi

    detected_major="$(cr_web_major_version "$version")"

    if [[ "$detected_major" != "$NPM_MAJOR" ]]; then
        cr_web_fail \
            "npm $version detected; expected major $NPM_MAJOR."
        cr_web_info "Path: ${path:-unknown}"
        return 1
    fi

    cr_web_pass "npm: $version"
    cr_web_info "npm path: ${path:-unknown}"

    return 0
}


# ============================================================
# Project files
# ============================================================

cr_web_node_check_project() {
    local rc=0

    if [[ -f "$REPO_DIR/package.json" ]]; then
        cr_web_pass "package.json"
    else
        cr_web_fail "package.json not found: $REPO_DIR/package.json"
        rc=1
    fi

    case "$PACKAGE_MANAGER" in
        npm)
            if [[ -f "$REPO_DIR/package-lock.json" ]]; then
                cr_web_pass "package-lock.json"
            else
                cr_web_fail \
                    "package-lock.json not found for npm project."
                rc=1
            fi
            ;;

        *)
            cr_web_fail \
                "Unsupported package manager in v1: $PACKAGE_MANAGER"
            rc=1
            ;;
    esac

    return "$rc"
}


# ============================================================
# Vite
# ============================================================

cr_web_node_check_vite() {
    local version

    if [[ ! -x "$REPO_DIR/node_modules/.bin/vite" ]]; then
        cr_web_warn "Local Vite is not currently installed."
        cr_web_info "Run dependency installation first: $INSTALL_COMMAND"
        return 1
    fi

    version="$(cr_web_vite_version || true)"

    if [[ -n "$version" ]]; then
        cr_web_pass "Vite: $version"
    else
        cr_web_pass "Vite executable available"
    fi

    return 0
}


# ============================================================
# Full runtime check
# ============================================================

cr_web_node_full_check() {
    local rc=0

    if ! cr_web_user_exists "$WEB_USER"; then
        cr_web_fail "Website user does not exist: $WEB_USER"
        return 1
    fi

    if [[ ! -d "$REPO_DIR" ]]; then
        cr_web_fail "Repository directory missing: $REPO_DIR"
        return 1
    fi

    cr_web_node_check_node || rc=1

    echo

    cr_web_node_check_npm || rc=1

    echo

    cr_web_node_check_project || rc=1

    echo

    cr_web_node_check_vite || true

    return "$rc"
}


# ============================================================
# Install server runtime
#
# Rules:
# - Ubuntu/Debian apt only in v1.
# - NodeSource is used for Node major configured by NODE_MAJOR.
# - Existing mismatched Node major is NOT automatically replaced.
# - npm major can be aligned explicitly.
# ============================================================

cr_web_node_install_runtime() {
    cr_web_require_root

    if ! cr_web_command_exists apt-get; then
        cr_web_fail \
            "Automatic Node installation currently supports apt-based systems only."
        return 1
    fi

    local installed_node=""
    local installed_major=""

    if cr_web_command_exists node; then
        installed_node="$(node -v 2>/dev/null || true)"
    fi

    if [[ -n "$installed_node" ]]; then
        installed_major="$(cr_web_major_version "$installed_node")"

        if [[ "$installed_major" != "$NODE_MAJOR" ]]; then
            cr_web_fail \
                "Node.js $installed_node is already installed."
            cr_web_warn \
                "Expected major $NODE_MAJOR; automatic replacement is disabled."
            cr_web_info \
                "Resolve the Node version explicitly before continuing."
            return 1
        fi

        cr_web_pass "Node.js already matches major $NODE_MAJOR"

    else
        cr_web_info "Installing Node.js $NODE_MAJOR.x from NodeSource..."

        export DEBIAN_FRONTEND=noninteractive
        export NEEDRESTART_MODE=l

        apt-get update || return 1

        apt-get install -y \
            ca-certificates \
            curl \
            gnupg \
            || return 1

        curl -fsSL \
            "https://deb.nodesource.com/setup_${NODE_MAJOR}.x" \
            | bash - \
            || return 1

        apt-get install -y nodejs || return 1
    fi

    if ! cr_web_command_exists npm; then
        cr_web_fail "npm is unavailable after Node.js installation."
        return 1
    fi

    local installed_npm
    local npm_major

    installed_npm="$(npm -v)"
    npm_major="$(cr_web_major_version "$installed_npm")"

    if [[ "$npm_major" != "$NPM_MAJOR" ]]; then
        cr_web_info \
            "Aligning npm major $npm_major -> $NPM_MAJOR..."

        npm install -g "npm@$NPM_MAJOR" || return 1
    fi

    echo

    cr_web_node_full_check
}


# ============================================================
# Dependencies
# ============================================================

cr_web_node_install_dependencies() {
    cr_web_node_check_node || return 1
    cr_web_node_check_npm || return 1
    cr_web_node_check_project || return 1

    cr_web_info \
        "Installing dependencies as $WEB_USER:"
    cr_web_info \
        "$INSTALL_COMMAND"

    if ! cr_web_node_run "$INSTALL_COMMAND"; then
        cr_web_fail "Dependency installation failed."
        return 1
    fi

    cr_web_pass "Dependencies installed"

    return 0
}


# ============================================================
# Build
# ============================================================

cr_web_node_build() {
    cr_web_node_check_node || return 1
    cr_web_node_check_npm || return 1
    cr_web_node_check_project || return 1

    cr_web_info "Building as $WEB_USER:"
    cr_web_info "$BUILD_COMMAND"

    if ! cr_web_node_run "$BUILD_COMMAND"; then
        cr_web_fail "Frontend build failed."
        return 1
    fi

    cr_web_pass "Frontend build completed"

    return 0
}


# ============================================================
# Build output verification
# ============================================================

cr_web_node_check_build() {
    local repo_path
    local build_path
    local marker_path
    local file_count
    local owner
    local group
    local mode
    local ignored
    local ignore_rc

    if ! cr_web_command_exists realpath; then
        cr_web_fail "Required command not found: realpath"
        return 1
    fi

    repo_path="$(realpath -e -- "$REPO_DIR")" || {
        cr_web_fail "Unable to resolve repository path: $REPO_DIR"
        return 1
    }

    build_path="$(realpath -e -- "$REPO_DIR/$BUILD_DIR")" || {
        cr_web_fail "Build directory missing or unreadable:"
        cr_web_info "$REPO_DIR/$BUILD_DIR"
        return 1
    }

    case "$build_path" in
        "$repo_path"/*)
            ;;
        *)
            cr_web_fail "Unsafe build directory:"
            cr_web_info "$build_path"
            cr_web_info "Build output must remain under: $repo_path"
            return 1
            ;;
    esac

    if [[ ! -d "$build_path" ]]; then
        cr_web_fail "Build output is not a directory: $build_path"
        return 1
    fi

    file_count="$(
        find "$build_path" -type f -printf '.' 2>/dev/null
    )" || {
        cr_web_fail "Unable to inspect build directory: $build_path"
        return 1
    }

    file_count="${#file_count}"

    if (( file_count == 0 )); then
        cr_web_fail "Build directory is empty: $build_path"
        return 1
    fi

    cr_web_pass "Build directory: $build_path"
    cr_web_info "Build files: $file_count"

    owner="$(stat -c '%U' "$build_path" 2>/dev/null)" || {
        cr_web_fail "Unable to read build directory owner."
        return 1
    }

    group="$(stat -c '%G' "$build_path" 2>/dev/null)" || {
        cr_web_fail "Unable to read build directory group."
        return 1
    }

    mode="$(stat -c '%a' "$build_path" 2>/dev/null)" || {
        cr_web_fail "Unable to read build directory permissions."
        return 1
    }

    cr_web_info "Owner/mode: $owner:$group $mode"

    if [[ "$owner" != "$WEB_USER" ]]; then
        cr_web_fail \
            "Build output owner is '$owner'; expected '$WEB_USER'."
        return 1
    fi

    cr_web_pass "Build output owned by $WEB_USER"

    if [[ -n "${BUILD_MARKER:-}" ]]; then
        marker_path="$(realpath -e -- "$REPO_DIR/$BUILD_MARKER")" || {
            cr_web_fail "Build marker missing or unreadable:"
            cr_web_info "$REPO_DIR/$BUILD_MARKER"
            return 1
        }

        case "$marker_path" in
            "$repo_path"/*)
                ;;
            *)
                cr_web_fail "Unsafe build marker path:"
                cr_web_info "$marker_path"
                return 1
                ;;
        esac

        if [[ ! -f "$marker_path" ]]; then
            cr_web_fail "Build marker is not a file: $marker_path"
            return 1
        fi

        cr_web_pass "Build marker: $BUILD_MARKER"
    fi

    ignored="$(
        sudo -H -u "$WEB_USER" \
            git -C "$REPO_DIR" \
            check-ignore -v -- "$BUILD_DIR" \
            2>/dev/null
    )"
    ignore_rc=$?

    if (( ignore_rc != 0 )); then
        if (( ignore_rc == 1 )); then
            cr_web_fail \
                "Build directory is not Git-ignored: $BUILD_DIR"
        else
            cr_web_fail \
                "Unable to verify Git-ignore state for: $BUILD_DIR"
            cr_web_info "git check-ignore exit code: $ignore_rc"
        fi

        return 1
    fi

    cr_web_pass "Build directory is git-ignored"
    printf '%s\n' "$ignored"

    return 0
}
