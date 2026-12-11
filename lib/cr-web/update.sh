#!/usr/bin/env bash

# ============================================================
# CR Server Tools - Update
# Self-update support for installed CR Server Tools.
# ============================================================


# ============================================================
# Update source
# ============================================================

CR_SERVER_TOOLS_REPO="${CR_SERVER_TOOLS_REPO:-crinfinity/cr-server-tools}"
CR_SERVER_TOOLS_CHANNEL="${CR_SERVER_TOOLS_CHANNEL:-main}"

CR_SERVER_TOOLS_RAW_ORIGIN="${CR_SERVER_TOOLS_RAW_ORIGIN:-https://raw.githubusercontent.com}"
CR_SERVER_TOOLS_GIT_ORIGIN="${CR_SERVER_TOOLS_GIT_ORIGIN:-https://github.com}"

CR_SERVER_TOOLS_LEGACY_BASE_URL="${CR_SERVER_TOOLS_BASE_URL:-}"

CR_SERVER_TOOLS_SOURCE_COMMIT=""
CR_SERVER_TOOLS_PINNED_BASE_URL=""

CR_WEB_BACKUP_ROOT="${CR_WEB_BACKUP_ROOT:-/var/backups/cr-server-tools}"


# ============================================================
# Immutable update-source resolution
# ============================================================

cr_web_update_resolve_source() {
    local remote_url
    local result
    local commit

    if [[ -n "$CR_SERVER_TOOLS_LEGACY_BASE_URL" ]]; then
        cr_web_fail \
            "CR_SERVER_TOOLS_BASE_URL is disabled because it bypasses commit pinning."
        cr_web_info \
            "Use CR_SERVER_TOOLS_REPO and CR_SERVER_TOOLS_CHANNEL instead."
        return 1
    fi

    if [[ ! "$CR_SERVER_TOOLS_REPO" =~ ^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$ ]]; then
        cr_web_fail \
            "Invalid GitHub repository slug: $CR_SERVER_TOOLS_REPO"
        return 1
    fi

    if [[ -z "$CR_SERVER_TOOLS_CHANNEL" ]]; then
        cr_web_fail "Update channel is empty."
        return 1
    fi

    if [[ "$CR_SERVER_TOOLS_CHANNEL" =~ ^[0-9a-fA-F]{40}$ ]]; then
        commit="${CR_SERVER_TOOLS_CHANNEL,,}"
    else
        if ! cr_web_command_exists git; then
            cr_web_fail \
                "git is required to resolve the immutable update source."
            return 1
        fi

        remote_url="${CR_SERVER_TOOLS_GIT_ORIGIN%/}/${CR_SERVER_TOOLS_REPO}.git"

        result="$(
            git ls-remote \
                --exit-code \
                "$remote_url" \
                "refs/heads/$CR_SERVER_TOOLS_CHANNEL" \
                2>/dev/null
        )" || {
            cr_web_fail \
                "Unable to resolve update branch: $CR_SERVER_TOOLS_CHANNEL"
            return 1
        }

        commit="${result%%$'\t'*}"
    fi

    if [[ ! "$commit" =~ ^[0-9a-fA-F]{40}$ ]]; then
        cr_web_fail "Invalid resolved Git commit: $commit"
        return 1
    fi

    CR_SERVER_TOOLS_SOURCE_COMMIT="${commit,,}"

    CR_SERVER_TOOLS_PINNED_BASE_URL="$(
        printf '%s/%s/%s' \
            "${CR_SERVER_TOOLS_RAW_ORIGIN%/}" \
            "$CR_SERVER_TOOLS_REPO" \
            "$CR_SERVER_TOOLS_SOURCE_COMMIT"
    )"

    cr_web_pass "Update source pinned:"
    cr_web_info "$CR_SERVER_TOOLS_SOURCE_COMMIT"

    return 0
}


# ============================================================
# Version helpers
# ============================================================

cr_web_update_remote_version() {
    if [[ -z "$CR_SERVER_TOOLS_PINNED_BASE_URL" ]]; then
        cr_web_fail "Update source has not been pinned."
        return 1
    fi

    curl \
        -fsSL \
        "$CR_SERVER_TOOLS_PINNED_BASE_URL/VERSION" \
        2>/dev/null \
        | tr -d '\r\n'
}


cr_web_update_version_compare() {
    local current="$1"
    local remote="$2"

    local current_major
    local current_minor
    local current_patch
    local remote_major
    local remote_minor
    local remote_patch

    if ! cr_web_version_is_valid "$current"; then
        cr_web_fail "Invalid installed VERSION: $current"
        return 2
    fi

    if ! cr_web_version_is_valid "$remote"; then
        cr_web_fail "Invalid remote VERSION: $remote"
        return 2
    fi

    IFS='.' read -r \
        current_major \
        current_minor \
        current_patch \
        <<< "$current"

    IFS='.' read -r \
        remote_major \
        remote_minor \
        remote_patch \
        <<< "$remote"

    if (( 10#$remote_major > 10#$current_major )); then
        printf '%s\n' "newer"
        return 0
    fi

    if (( 10#$remote_major < 10#$current_major )); then
        printf '%s\n' "older"
        return 0
    fi

    if (( 10#$remote_minor > 10#$current_minor )); then
        printf '%s\n' "newer"
        return 0
    fi

    if (( 10#$remote_minor < 10#$current_minor )); then
        printf '%s\n' "older"
        return 0
    fi

    if (( 10#$remote_patch > 10#$current_patch )); then
        printf '%s\n' "newer"
        return 0
    fi

    if (( 10#$remote_patch < 10#$current_patch )); then
        printf '%s\n' "older"
        return 0
    fi

    printf '%s\n' "equal"
    return 0
}


# ============================================================
# Update check
# ============================================================

cr_web_update_check() {
    local current
    local remote
    local comparison

    if ! cr_web_command_exists curl; then
        cr_web_fail "curl is required for update checks."
        return 1
    fi

    if ! cr_web_update_resolve_source; then
        return 1
    fi

    current="$(cr_web_version)"

    cr_web_info "Installed version: $current"
    cr_web_info "Checking: $CR_SERVER_TOOLS_REPO ($CR_SERVER_TOOLS_CHANNEL)"

    remote="$(cr_web_update_remote_version || true)"

    if [[ -z "$remote" ]]; then
        cr_web_fail "Unable to retrieve remote VERSION."
        return 1
    fi

    cr_web_info "Remote version   : $remote"

    if ! comparison="$(
        cr_web_update_version_compare "$current" "$remote"
    )"; then
        return 1
    fi

    case "$comparison" in
        equal)
            cr_web_pass "CR Server Tools is up to date."
            return 0
            ;;

        newer)
            cr_web_warn "A newer CR Server Tools version is available."
            return 10
            ;;

        older)
            cr_web_warn \
                "Installed version is newer than the configured update source."
            return 11
            ;;
    esac

    return 1
}


# ============================================================
# Canonical release manifest
# ============================================================

cr_web_update_release_files() {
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
# Download release tree
# ============================================================

cr_web_update_download_file() {
    local relative_path="$1"
    local destination_root="$2"

    local url
    local destination

    if [[ -z "$CR_SERVER_TOOLS_PINNED_BASE_URL" ]]; then
        cr_web_fail "Update source has not been pinned."
        return 1
    fi

    url="$CR_SERVER_TOOLS_PINNED_BASE_URL/$relative_path"
    destination="$destination_root/$relative_path"

    mkdir -p "$(dirname "$destination")" || return 1

    cr_web_info "Downloading: $relative_path"

    curl \
        -fsSL \
        "$url" \
        -o "$destination"
}


cr_web_update_download_tree() {
    local destination_root="$1"
    local relative_path

    while IFS= read -r relative_path; do
        [[ -n "$relative_path" ]] || continue

        if ! cr_web_update_download_file \
            "$relative_path" \
            "$destination_root"
        then
            cr_web_fail "Download failed: $relative_path"
            return 1
        fi
    done < <(cr_web_update_release_files)

    return 0
}


# ============================================================
# Download validation
# ============================================================

cr_web_update_validate_tree() {
    local source_root="$1"
    local expected_version="${2:-}"
    local relative_path
    local script
    local downloaded_version

    if ! cr_web_version_is_valid "$expected_version"; then
        cr_web_fail \
            "Expected update VERSION is invalid: $expected_version"
        return 1
    fi

    echo
    cr_web_info "Validating downloaded release tree..."

    while IFS= read -r relative_path; do
        [[ -n "$relative_path" ]] || continue

        if [[ ! -f "$source_root/$relative_path" ]]; then
            cr_web_fail \
                "Downloaded release file missing: $relative_path"
            return 1
        fi
    done < <(cr_web_update_release_files)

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

    for script in "${scripts[@]}"; do
        if ! bash -n "$source_root/$script"; then
            cr_web_fail "Syntax validation failed: $script"
            return 1
        fi

        cr_web_pass "Syntax: $script"
    done

    downloaded_version="$(
        tr -d '\r\n' \
            < "$source_root/VERSION"
    )"

    if ! cr_web_version_is_valid "$downloaded_version"; then
        cr_web_fail \
            "Downloaded VERSION is invalid: $downloaded_version"
        return 1
    fi

    if [[ "$downloaded_version" != "$expected_version" ]]; then
        cr_web_fail "Downloaded VERSION does not match update decision."
        cr_web_info "Expected  : $expected_version"
        cr_web_info "Downloaded: $downloaded_version"
        return 1
    fi

    cr_web_pass "Downloaded version: $downloaded_version"
    cr_web_pass "Release tree completeness verified"

    return 0
}


# ============================================================
# Backup current installation
# ============================================================

cr_web_update_backup() {
    local backup_root="$1"

    mkdir -p "$backup_root" || return 1

    if [[ -f "$CR_WEB_BIN_PATH" ]]; then
        mkdir -p "$backup_root/bin"

        cp -a \
            "$CR_WEB_BIN_PATH" \
            "$backup_root/bin/cr-web" \
            || return 1
    fi

    if [[ -d "$CR_WEB_LIB_DIR" ]]; then
        mkdir -p "$backup_root/lib"

        cp -a \
            "$CR_WEB_LIB_DIR" \
            "$backup_root/lib/cr-web" \
            || return 1
    fi

    if [[ -d "$CR_WEB_SHARE_DIR" ]]; then
        mkdir -p "$backup_root/share"

        cp -a \
            "$CR_WEB_SHARE_DIR" \
            "$backup_root/share/cr-server-tools" \
            || return 1
    fi

    cr_web_pass "Current installation backed up:"
    cr_web_info "$backup_root"
}


# ============================================================
# Rollback
# ============================================================

cr_web_update_remove_managed_tree() {
    rm -f -- "$CR_WEB_BIN_PATH" || return 1
    rm -rf -- "$CR_WEB_LIB_DIR" || return 1
    rm -rf -- "$CR_WEB_SHARE_DIR" || return 1

    return 0
}


cr_web_update_restore_backup() {
    local backup_root="$1"
    local lib_parent
    local share_parent

    lib_parent="$(dirname -- "$CR_WEB_LIB_DIR")"
    share_parent="$(dirname -- "$CR_WEB_SHARE_DIR")"

    cr_web_warn "Rolling back CR Server Tools update..."

    if ! cr_web_update_remove_managed_tree; then
        cr_web_fail \
            "Unable to remove partially installed CR Server Tools."
        return 1
    fi

    if [[ -f "$backup_root/bin/cr-web" ]]; then
        install \
            -d \
            -m 755 \
            -o root \
            -g root \
            "$CR_WEB_BIN_DIR" \
            || return 1

        cp -a \
            "$backup_root/bin/cr-web" \
            "$CR_WEB_BIN_PATH" \
            || return 1
    fi

    if [[ -d "$backup_root/lib/cr-web" ]]; then
        install \
            -d \
            -m 755 \
            -o root \
            -g root \
            "$lib_parent" \
            || return 1

        cp -a \
            "$backup_root/lib/cr-web" \
            "$CR_WEB_LIB_DIR" \
            || return 1
    fi

    if [[ -d "$backup_root/share/cr-server-tools" ]]; then
        install \
            -d \
            -m 755 \
            -o root \
            -g root \
            "$share_parent" \
            || return 1

        cp -a \
            "$backup_root/share/cr-server-tools" \
            "$CR_WEB_SHARE_DIR" \
            || return 1
    fi

    cr_web_pass "Previous CR Server Tools installation restored."

    return 0
}


# ============================================================
# Install downloaded tree
# ============================================================

cr_web_update_install_tree() {
    local source_root="$1"

    install \
        -d \
        -m 755 \
        -o root \
        -g root \
        "$CR_WEB_BIN_DIR" \
        "$CR_WEB_LIB_DIR" \
        "$CR_WEB_SHARE_DIR" \
        "$CR_WEB_SHARE_DIR/templates" \
        || return 1

    install \
        -m 755 \
        -o root \
        -g root \
        "$source_root/bin/cr-web" \
        "$CR_WEB_BIN_PATH" \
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
            "$CR_WEB_LIB_DIR/$module" \
            || return 1
    done

    install -m 644 -o root -g root "$source_root/lib/cr-web/project.py" "$CR_WEB_LIB_DIR/project.py" || return 1
    for module in service.py service_policy.py; do
        install -m 644 -o root -g root "$source_root/lib/cr-web/$module" "$CR_WEB_LIB_DIR/$module" || return 1
    done
    install -m 644 -o root -g root "$source_root/templates/node-service.example.json" "$CR_WEB_SHARE_DIR/templates/node-service.example.json" || return 1

    install \
        -m 644 \
        -o root \
        -g root \
        "$source_root/VERSION" \
        "$CR_WEB_SHARE_DIR/VERSION" \
        || return 1

    install \
        -m 644 \
        -o root \
        -g root \
        "$source_root/templates/site.conf.example" \
        "$CR_WEB_SHARE_DIR/templates/site.conf.example" \
        || return 1

    return 0
}


# ============================================================
# Apply update
# ============================================================

cr_web_update_apply() {
    cr_web_require_root

    if ! cr_web_command_exists curl; then
        cr_web_fail "curl is required to update CR Server Tools."
        return 1
    fi

    local current
    local remote
    local comparison
    local temp_root
    local backup_root

    if ! cr_web_update_resolve_source; then
        return 1
    fi

    current="$(cr_web_version)"

    remote="$(cr_web_update_remote_version || true)"

    if [[ -z "$remote" ]]; then
        cr_web_fail "Unable to retrieve remote VERSION."
        return 1
    fi

    if ! comparison="$(
        cr_web_update_version_compare "$current" "$remote"
    )"; then
        return 1
    fi

    echo
    cr_web_info "Installed version: $current"
    cr_web_info "Remote version   : $remote"

    case "$comparison" in
        equal)
            cr_web_pass "Already up to date."
            return 0
            ;;

        older)
            cr_web_fail \
                "Refusing automatic downgrade from $current to $remote."
            return 1
            ;;

        newer)
            ;;
    esac

    echo

    if ! cr_web_wizard_confirm \
        "Update CR Server Tools to $remote?" \
        yes
    then
        cr_web_info "Update cancelled."
        return 0
    fi

    temp_root="$(mktemp -d)" || {
        cr_web_fail "Unable to create temporary update directory."
        return 1
    }

    if ! cr_web_ensure_directory \
        "$CR_WEB_BACKUP_ROOT" \
        700 \
        root \
        root
    then
        rm -rf -- "$temp_root"
        cr_web_fail "Unable to prepare update backup directory."
        return 1
    fi

    backup_root="$(
        mktemp -d \
            "${CR_WEB_BACKUP_ROOT%/}/$(date '+%Y%m%d-%H%M%S')-XXXXXX"
    )" || {
        rm -rf -- "$temp_root"
        cr_web_fail "Unable to create unique update backup."
        return 1
    }

    echo
    cr_web_info "Downloading CR Server Tools $remote..."

    if ! cr_web_update_download_tree "$temp_root"; then
        rm -rf "$temp_root"
        return 1
    fi

    echo

    if ! cr_web_update_validate_tree \
        "$temp_root" \
        "$remote"
    then
        rm -rf "$temp_root"
        cr_web_fail "Update validation failed. Existing installation untouched."
        return 1
    fi

    echo
    cr_web_info "Backing up current installation..."

    if ! cr_web_update_backup "$backup_root"; then
        rm -rf "$temp_root"
        cr_web_fail "Backup failed. Update aborted."
        return 1
    fi

    echo
    cr_web_info "Installing update..."

    if ! cr_web_update_install_tree "$temp_root"; then
        rm -rf "$temp_root"

        cr_web_fail "Update installation failed."

        if cr_web_update_restore_backup "$backup_root"; then
            cr_web_pass "Rollback completed successfully."
        else
            cr_web_fail "ROLLBACK FAILED."
            cr_web_warn "Manual recovery backup:"
            cr_web_info "$backup_root"
        fi

        return 1
    fi

    rm -rf "$temp_root"

    echo

    if ! bash -n "$CR_WEB_BIN_PATH" || ! python3 -B "$CR_WEB_LIB_DIR/service.py" --help >/dev/null; then
        cr_web_fail "Installed cr-web failed syntax validation."

        if cr_web_update_restore_backup "$backup_root"; then
            cr_web_pass "Rollback completed successfully."
        else
            cr_web_fail "ROLLBACK FAILED."
            cr_web_warn "Manual recovery backup:"
            cr_web_info "$backup_root"
        fi

        return 1
    fi

    cr_web_pass "CR Server Tools updated successfully."
    cr_web_info "Installed version: $remote"
    cr_web_info "Backup: $backup_root"

    echo
    cr_web_warn \
        "Website configs and deploy keys were not modified."

    return 0
}
