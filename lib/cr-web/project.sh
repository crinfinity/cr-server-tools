#!/usr/bin/env bash
# Opt-in WordPress project workflow. Legacy site profiles are not rewritten.
cr_web_project_exec() {
    command -v python3 >/dev/null || { cr_web_fail 'python3 is required for project workflows.'; return 1; }
    python3 "$CR_WEB_LIB_DIR/project.py" "$@" \
      --site-id "$SITE_ID" --site-root "$SITE_ROOT" --web-user "$WEB_USER" \
      --repo-dir "$REPO_DIR" --repo-url "$GIT_REMOTE_URL" --branch "$GIT_BRANCH" \
      --domain "$DOMAIN" --deploy-key "${DEPLOY_KEY:-}" \
      --config-root "$CR_WEB_CONFIG_ROOT" --node-major "$NODE_MAJOR" --npm-major "$NPM_MAJOR"
}
cr_web_project_run() { cr_web_project_exec "$@"; }
cr_web_project_configure() { cr_web_project_exec configure "$@"; }
cr_web_project_command() {
    local action="${1:-status}" id="${2:-}"
    [[ "$id" =~ ^[a-z0-9][a-z0-9._-]*$ ]] || { cr_web_fail 'A valid site ID is required.'; return 1; }
    cr_web_require_root
    cr_web_site_load "$CR_WEB_SITES_DIR/$id.conf" || return 1
    shift 2
    cr_web_project_exec "$action" "$@"
}
cr_web_project_menu() {
    local action
    while true; do
        cr_web_clear
        cr_ui_header 'PROJECT STATUS' "$NAME  |  $SITE_ID"
        cr_ui_section 'CURRENT RELEASE / LAST OPERATION'
        cr_web_project_exec status || return 1
        cr_ui_panel_open ACTIONS
        cr_ui_item h 'Check website health'
        cr_ui_item r 'Resume last operation'
        cr_ui_item 0 Back
        cr_ui_prompt action || return 0
        case "$action" in
          0|q|'') return 0;;
          h) cr_web_project_exec health; cr_web_pause;;
          r) cr_web_project_exec resume; cr_web_pause;;
          *) cr_web_warn 'Choose h, r or 0.'; cr_web_pause;;
        esac
    done
}
cr_web_project_realtime() { cr_web_project_exec realtime; }
