#!/usr/bin/env bash

# ============================================================
# CR Server Tools - Deploy
# Deployment prechecks, diagnostics and safe deploy pipeline.
# ============================================================


# ============================================================
# Site / filesystem checks
# ============================================================

cr_web_deploy_check_user() {
    if ! cr_web_user_exists "$WEB_USER"; then
        cr_web_fail "Website user does not exist: $WEB_USER"
        return 1
    fi

    cr_web_pass "Website user: $WEB_USER"
    return 0
}


cr_web_deploy_check_paths() {
    local rc=0

    if [[ -d "$SITE_ROOT" ]]; then
        cr_web_pass "Site root: $SITE_ROOT"
    else
        cr_web_fail "Site root missing: $SITE_ROOT"
        rc=1
    fi

    if [[ -d "$REPO_DIR" ]]; then
        cr_web_pass "Repository path: $REPO_DIR"
    else
        cr_web_fail "Repository path missing: $REPO_DIR"
        rc=1
    fi

    return "$rc"
}


cr_web_deploy_check_ownership() {
    local rc=0
    local path
    local owner
    local group
    local mode

    for path in \
        "$SITE_ROOT" \
        "$REPO_DIR" \
        "$REPO_DIR/.git"
    do
        [[ -e "$path" ]] || continue

        owner="$(stat -c '%U' "$path" 2>/dev/null || true)"
        group="$(stat -c '%G' "$path" 2>/dev/null || true)"
        mode="$(stat -c '%a' "$path" 2>/dev/null || true)"

        cr_web_info \
            "$path -> ${owner:-unknown}:${group:-unknown} ${mode:-unknown}"

        if [[ "$path" == "$REPO_DIR" || "$path" == "$REPO_DIR/.git" ]]; then
            if [[ "$owner" != "$WEB_USER" ]]; then
                cr_web_fail \
                    "Critical path is not owned by $WEB_USER: $path"
                rc=1
            fi
        elif [[ "$owner" != "$WEB_USER" ]]; then
            cr_web_warn \
                "Site root owner differs from website user: $owner"
        fi
    done

    if (( rc == 0 )); then
        cr_web_pass "Critical ownership checks passed"
    fi

    return "$rc"
}


# ============================================================
# Required server commands
# ============================================================

cr_web_deploy_check_tools() {
    local rc=0
    local command_name

    local commands=(
        git
        ssh
        ssh-keygen
        sudo
        stat
        find
        realpath
        getent
    )

    for command_name in "${commands[@]}"; do
        if cr_web_command_exists "$command_name"; then
            cr_web_pass \
                "$command_name: $(cr_web_command_path "$command_name")"
        else
            cr_web_fail "Missing command: $command_name"
            rc=1
        fi
    done

    return "$rc"
}


# ============================================================
# Deploy precheck
# ============================================================

cr_web_deploy_precheck() {
    local rc=0

    cr_web_header "Deploy Precheck - $NAME"

    echo
    echo "=== SERVER TOOLS ==="

    cr_web_deploy_check_tools || rc=1

    echo
    echo "=== WEBSITE ==="

    cr_web_deploy_check_user || rc=1
    cr_web_deploy_check_paths || rc=1

    if (( rc != 0 )); then
        cr_web_fail "Website precheck failed."
        return 1
    fi

    echo
    echo "=== OWNERSHIP ==="

    cr_web_deploy_check_ownership || rc=1

    echo
    echo "=== GIT ==="

    cr_web_git_check_repo || rc=1
    cr_web_git_check_branch || rc=1
    cr_web_git_check_remote || rc=1
    cr_web_git_check_clean || rc=1

    echo
    echo "=== DEPLOY KEY ==="

    cr_web_git_check_key || rc=1

    echo
    echo "=== GIT AUTHENTICATION ==="

    cr_web_git_check_auth || rc=1

    echo
    echo "=== NODE / NPM / PROJECT ==="

    cr_web_node_check_node || rc=1
    cr_web_node_check_npm || rc=1
    cr_web_node_check_project || rc=1

    if (( rc != 0 )); then
        echo
        cr_web_fail "Deploy precheck failed."
        return 1
    fi

    echo
    cr_web_pass "Deploy precheck completed"

    return 0
}


# ============================================================
# Full diagnostics
#
# Diagnostics do not pull or build.
# Git compare performs fetch only.
# ============================================================

cr_web_deploy_diagnostics() {
    local rc=0

    cr_web_header "Deploy Diagnostics - $NAME"

    echo
    echo "=== SERVER TOOLS ==="

    cr_web_deploy_check_tools || rc=1

    echo
    echo "=== WEBSITE ==="

    cr_web_deploy_check_user || rc=1
    cr_web_deploy_check_paths || rc=1

    echo
    echo "=== OWNERSHIP ==="

    cr_web_deploy_check_ownership || rc=1

    echo
    echo "=== GIT ==="

    cr_web_git_check_repo || rc=1
    cr_web_git_check_branch || rc=1
    cr_web_git_check_remote || rc=1
    cr_web_git_check_clean || rc=1

    echo
    echo "=== DEPLOY KEY ==="

    cr_web_git_check_key || rc=1

    echo
    echo "=== GIT AUTHENTICATION ==="

    cr_web_git_check_auth || rc=1

    echo
    echo "=== FETCH / COMPARE ==="

    cr_web_git_compare_origin || rc=1

    echo
    echo "=== NODE / NPM / VITE ==="

    cr_web_node_full_check || rc=1

    echo
    echo "=== BUILD OUTPUT ==="

    cr_web_node_check_build || rc=1

    echo

    if (( rc == 0 )); then
        cr_web_pass "FULL DIAGNOSTICS PASSED"
        return 0
    fi

    cr_web_fail "FULL DIAGNOSTICS FOUND ISSUES"
    return 1
}


# ============================================================
# Safe deployment
# ============================================================

cr_web_deploy_latest() {
    cr_web_require_root

    cr_web_clear
    cr_web_header "Deploy Latest - $NAME"

    echo
    printf ' Domain     : %s\n' "$DOMAIN"
    printf ' User       : %s\n' "$WEB_USER"
    printf ' Repository : %s\n' "$REPO_DIR"
    printf ' Branch     : %s/%s\n' "$GIT_REMOTE" "$GIT_BRANCH"
    echo

    echo "=== 1/6 PRECHECK ==="
    echo

    if ! cr_web_deploy_precheck; then
        echo
        cr_web_fail "DEPLOY ABORTED"
        return 1
    fi

    echo
    echo "=== 2/6 SAFE PULL ==="
    echo

    if ! cr_web_git_safe_pull; then
        echo
        cr_web_fail "DEPLOY ABORTED DURING GIT PULL"
        return 1
    fi

    echo
    echo "=== 3/6 DEPENDENCIES ==="
    echo

    if ! cr_web_node_install_dependencies; then
        echo
        cr_web_fail "DEPLOY ABORTED DURING DEPENDENCY INSTALLATION"
        return 1
    fi

    echo
    echo "=== 4/6 BUILD ==="
    echo

    if ! cr_web_node_build; then
        echo
        cr_web_fail "DEPLOY ABORTED DURING BUILD"
        return 1
    fi

    echo
    echo "=== 5/6 VERIFY BUILD ==="
    echo

    if ! cr_web_node_check_build; then
        echo
        cr_web_fail "DEPLOY ABORTED DURING BUILD VERIFICATION"
        return 1
    fi

    echo
    echo "=== 6/6 FINAL GIT CHECK ==="
    echo

    if ! cr_web_git_check_clean; then
        echo
        cr_web_fail \
            "DEPLOY FINISHED WITH UNEXPECTED GIT CHANGES"
        return 1
    fi

    echo
    cr_web_hr
    cr_web_pass "DEPLOY SUCCESS"
    cr_web_hr

    return 0
}
