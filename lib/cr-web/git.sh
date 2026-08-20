#!/usr/bin/env bash

# ============================================================
# CR Server Tools - Git
# Safe Git checks, authentication, compare and pull operations.
# ============================================================


# ============================================================
# Deploy key
# ============================================================

cr_web_git_deploy_key() {
    local home

    if [[ -n "${DEPLOY_KEY:-}" ]]; then
        printf '%s\n' "$DEPLOY_KEY"
        return 0
    fi

    home="$(cr_web_user_home "$WEB_USER")"

    if [[ -z "$home" ]]; then
        return 1
    fi

    printf '%s/.ssh/%s_deploy\n' \
        "$home" \
        "$SITE_ID"
}


cr_web_git_validate_deploy_key_path() {
    local key
    local home
    local ssh_root
    local key_resolved
    local ssh_root_resolved

    if ! cr_web_user_exists "$WEB_USER"; then
        cr_web_fail "Website user does not exist: $WEB_USER"
        return 1
    fi

    home="$(cr_web_user_home "$WEB_USER")"

    if [[ -z "$home" ]]; then
        cr_web_fail "Unable to determine HOME for $WEB_USER"
        return 1
    fi

    key="$(cr_web_git_deploy_key)" || {
        cr_web_fail "Unable to determine deploy key path."
        return 1
    }

    if ! cr_web_command_exists realpath; then
        cr_web_fail "Required command not found: realpath"
        return 1
    fi

    ssh_root="$home/.ssh"

    key_resolved="$(realpath -m -- "$key")" || {
        cr_web_fail "Unable to resolve deploy key path: $key"
        return 1
    }

    ssh_root_resolved="$(realpath -m -- "$ssh_root")" || {
        cr_web_fail "Unable to resolve SSH directory: $ssh_root"
        return 1
    }

    case "$key_resolved" in
        "$ssh_root_resolved"/*)
            ;;
        *)
            cr_web_fail "Unsafe deploy key path:"
            cr_web_info "$key_resolved"
            cr_web_info \
                "Deploy keys must remain under: $ssh_root_resolved"
            return 1
            ;;
    esac

    if [[ "$key_resolved" == *.pub ]]; then
        cr_web_fail \
            "DEPLOY_KEY must point to the private key, not a .pub file."
        return 1
    fi

    return 0
}


cr_web_git_ssh_command() {
    local key

    cr_web_git_validate_deploy_key_path || return 1

    key="$(cr_web_git_deploy_key)" || return 1

    printf 'ssh -i %s -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new' \
        "$key"
}


# ============================================================
# Run Git as website user
# ============================================================

cr_web_git_run() {
    local ssh_command

    ssh_command="$(cr_web_git_ssh_command)" || {
        cr_web_fail "Unable to resolve Git deploy key."
        return 1
    }

    sudo -H -u "$WEB_USER" \
        env GIT_SSH_COMMAND="$ssh_command" \
        git -C "$REPO_DIR" \
        "$@"
}


# ============================================================
# Repository
# ============================================================

cr_web_git_check_repo() {
    if ! cr_web_user_exists "$WEB_USER"; then
        cr_web_fail "Website user does not exist: $WEB_USER"
        return 1
    fi

    if [[ ! -d "$REPO_DIR" ]]; then
        cr_web_fail "Repository directory does not exist: $REPO_DIR"
        return 1
    fi

    if ! sudo -H -u "$WEB_USER" \
        git -C "$REPO_DIR" \
        rev-parse --is-inside-work-tree >/dev/null 2>&1
    then
        cr_web_fail "Invalid Git repository: $REPO_DIR"
        return 1
    fi

    cr_web_pass "Git repository valid"
    return 0
}


cr_web_git_current_branch() {
    sudo -H -u "$WEB_USER" \
        git -C "$REPO_DIR" \
        branch --show-current 2>/dev/null
}


cr_web_git_remote_url() {
    sudo -H -u "$WEB_USER" \
        git -C "$REPO_DIR" \
        remote get-url "$GIT_REMOTE" 2>/dev/null
}


cr_web_git_check_branch() {
    local branch

    branch="$(cr_web_git_current_branch || true)"

    if [[ "$branch" != "$GIT_BRANCH" ]]; then
        cr_web_fail \
            "Current branch '${branch:-<detached>}' does not match expected '$GIT_BRANCH'."
        return 1
    fi

    cr_web_pass "Branch: $branch"
}


cr_web_git_check_remote() {
    local url

    url="$(cr_web_git_remote_url || true)"

    if [[ -z "$url" ]]; then
        cr_web_fail "Git remote not found: $GIT_REMOTE"
        return 1
    fi

    cr_web_pass "Remote $GIT_REMOTE: $url"

    if [[ -n "${GIT_REMOTE_URL:-}" ]] \
        && [[ "$url" != "$GIT_REMOTE_URL" ]]
    then
        cr_web_fail "Remote URL does not match site configuration."
        cr_web_info "Expected: $GIT_REMOTE_URL"
        cr_web_info "Actual  : $url"
        return 1
    fi

    return 0
}


# ============================================================
# Working tree
# ============================================================

cr_web_git_status_short() {
    sudo -H -u "$WEB_USER" \
        git -C "$REPO_DIR" \
        status --short
}


cr_web_git_status() {
    sudo -H -u "$WEB_USER" \
        git -C "$REPO_DIR" \
        status -sb

    echo

    cr_web_git_status_short
}


cr_web_git_check_clean() {
    local status
    local rc

    status="$(cr_web_git_status_short)"
    rc=$?

    if (( rc != 0 )); then
        cr_web_fail "Unable to read Git working tree status."
        cr_web_info "Repository: $REPO_DIR"
        cr_web_info "Git exit code: $rc"
        return 1
    fi

    if [[ -z "$status" ]]; then
        cr_web_pass "Working tree clean"
        return 0
    fi

    cr_web_fail "Working tree contains local changes:"
    echo
    printf '%s\n' "$status"

    return 1
}


# ============================================================
# Deploy key checks
# ============================================================

cr_web_git_check_key() {
    local key owner mode

    cr_web_git_validate_deploy_key_path || return 1

    key="$(cr_web_git_deploy_key)" || {
        cr_web_fail "Unable to determine deploy key path."
        return 1
    }

    if [[ ! -f "$key" ]]; then
        cr_web_fail "Deploy key not found: $key"
        return 1
    fi

    owner="$(stat -c '%U' "$key" 2>/dev/null || true)"
    mode="$(stat -c '%a' "$key" 2>/dev/null || true)"

    cr_web_pass "Deploy key: $key"

    if [[ "$owner" != "$WEB_USER" ]]; then
        cr_web_fail \
            "Deploy key owner is '$owner'; expected '$WEB_USER'."
        return 1
    fi

    cr_web_pass "Deploy key owner: $owner"

    case "$mode" in
        400|600)
            cr_web_pass "Deploy key permissions: $mode"
            ;;
        *)
            cr_web_fail \
                "Unsafe deploy key permissions: ${mode:-unknown} (expected 600 or 400)."
            return 1
            ;;
    esac

    if [[ -f "$key.pub" ]]; then
        cr_web_pass "Public key available: $key.pub"
    else
        cr_web_warn "Public key file not found: $key.pub"
    fi

    return 0
}


# ============================================================
# Git SSH authentication
# ============================================================

cr_web_git_check_auth() {
    local key output rc

    cr_web_git_validate_deploy_key_path || return 1

    key="$(cr_web_git_deploy_key)" || {
        cr_web_fail "Unable to determine deploy key path."
        return 1
    }

    if [[ ! -f "$key" ]]; then
        cr_web_fail "Deploy key not found: $key"
        return 1
    fi

    output="$(
        sudo -H -u "$WEB_USER" \
            ssh \
            -T \
            -i "$key" \
            -o IdentitiesOnly=yes \
            -o StrictHostKeyChecking=accept-new \
            "$GIT_SSH_USER@$GIT_HOST" \
            2>&1
    )"

    rc=$?

    printf '%s\n' "$output"

    if grep -qiE \
        'successfully authenticated|authenticated|welcome to gitlab' \
        <<<"$output"
    then
        cr_web_pass "Git SSH authentication succeeded"
        return 0
    fi

    cr_web_fail "Git SSH authentication failed (SSH exit $rc)"
    return 1
}


# ============================================================
# Fetch / compare
# ============================================================

cr_web_git_fetch() {
    cr_web_info "Fetching $GIT_REMOTE..."

    if ! cr_web_git_run fetch "$GIT_REMOTE"; then
        cr_web_fail "Git fetch failed."
        return 1
    fi

    cr_web_pass "Fetch completed"
}


cr_web_git_compare_origin() {
    local counts

    CR_WEB_GIT_AHEAD=0
    CR_WEB_GIT_BEHIND=0

    cr_web_git_check_repo || return 1
    cr_web_git_check_branch || return 1
    cr_web_git_check_remote || return 1
    cr_web_git_check_clean || return 1
    cr_web_git_fetch || return 1

    counts="$(
        sudo -H -u "$WEB_USER" \
            git -C "$REPO_DIR" \
            rev-list \
            --left-right \
            --count \
            "HEAD...${GIT_REMOTE}/${GIT_BRANCH}"
    )" || {
        cr_web_fail "Unable to compare local branch with remote."
        return 1
    }

    read -r CR_WEB_GIT_AHEAD CR_WEB_GIT_BEHIND <<<"$counts"

    cr_web_info "Local ahead : $CR_WEB_GIT_AHEAD"
    cr_web_info "Remote ahead: $CR_WEB_GIT_BEHIND"

    if (( CR_WEB_GIT_AHEAD > 0 && CR_WEB_GIT_BEHIND > 0 )); then
        cr_web_fail "Local and remote branches have diverged."
        return 2
    fi

    if (( CR_WEB_GIT_AHEAD > 0 )); then
        cr_web_fail \
            "Server contains $CR_WEB_GIT_AHEAD local commit(s)."
        return 2
    fi

    if (( CR_WEB_GIT_BEHIND == 0 )); then
        cr_web_pass "Repository already up to date"
    else
        cr_web_pass \
            "Safe fast-forward available: $CR_WEB_GIT_BEHIND commit(s)"
    fi

    return 0
}


# ============================================================
# Safe pull
# ============================================================

cr_web_git_safe_pull() {
    local rc
    local target_commit
    local final_commit

    cr_web_git_compare_origin
    rc=$?

    if (( rc != 0 )); then
        cr_web_fail "Safe pull aborted."
        return "$rc"
    fi

    target_commit="$(
        sudo -H -u "$WEB_USER" \
            git -C "$REPO_DIR" \
            rev-parse \
            "${GIT_REMOTE}/${GIT_BRANCH}"
    )" || {
        cr_web_fail \
            "Unable to resolve fetched remote commit."
        return 1
    }

    cr_web_info "Fetched target commit: $target_commit"

    if (( CR_WEB_GIT_BEHIND == 0 )); then
        final_commit="$(
            sudo -H -u "$WEB_USER" \
                git -C "$REPO_DIR" \
                rev-parse HEAD
        )" || {
            cr_web_fail "Unable to resolve current HEAD."
            return 1
        }

        if [[ "$final_commit" != "$target_commit" ]]; then
            cr_web_fail \
                "HEAD does not match fetched remote commit."
            cr_web_info "HEAD   : $final_commit"
            cr_web_info "Remote : $target_commit"
            return 1
        fi

        cr_web_pass "Repository already at fetched target commit"
        return 0
    fi

    cr_web_info \
        "Fast-forwarding to fetched $GIT_REMOTE/$GIT_BRANCH..."

    if ! cr_web_git_run \
        merge \
        --ff-only \
        "${GIT_REMOTE}/${GIT_BRANCH}"
    then
        cr_web_fail "Git fast-forward merge failed."
        return 1
    fi

    final_commit="$(
        sudo -H -u "$WEB_USER" \
            git -C "$REPO_DIR" \
            rev-parse HEAD
    )" || {
        cr_web_fail "Unable to resolve HEAD after fast-forward."
        return 1
    }

    if [[ "$final_commit" != "$target_commit" ]]; then
        cr_web_fail \
            "HEAD does not match the fetched deployment target."
        cr_web_info "Expected: $target_commit"
        cr_web_info "Actual  : $final_commit"
        return 1
    fi

    cr_web_git_check_clean || return 1

    cr_web_pass "Safe fast-forward completed"
    cr_web_info "Deployed commit: $final_commit"

    return 0
}


# ============================================================
# Complete Git check
# ============================================================

cr_web_git_full_check() {
    local rc=0

    cr_web_git_check_repo || rc=1
    cr_web_git_check_branch || rc=1
    cr_web_git_check_remote || rc=1
    cr_web_git_check_clean || rc=1

    echo

    cr_web_git_check_key || rc=1

    echo

    cr_web_git_check_auth || rc=1

    return "$rc"
}
