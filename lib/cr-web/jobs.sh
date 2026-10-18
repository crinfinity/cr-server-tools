#!/usr/bin/env bash
# Subscreen presentation; scheduler actions retain the existing project adapter.
cr_web_jobs_menu() {
    local action
    while true; do
        cr_web_clear
        cr_ui_header 'SCHEDULED JOBS' "$NAME  |  $SITE_ID"
        cr_ui_section 'CURRENT STATUS'
        cr_web_project_exec jobs-status || return 1
        cr_ui_panel_open ACTIONS
        cr_ui_item 1 'Install / start ServiceControl timer' 'Checks every 60 seconds; Central work remains due-driven'
        cr_ui_item 2 'View recent ServiceControl log'
        cr_ui_item 0 Back
        cr_ui_prompt action || return 0
        case "$action" in
          0|q|'') return 0;;
          1|i) cr_web_project_exec jobs-install; cr_web_pause;;
          2|l) cr_ui_section 'RECENT LOG'; cr_web_project_exec jobs-log; cr_web_pause;;
          *) cr_web_warn 'Choose 1, 2 or 0.'; cr_web_pause;;
        esac
    done
}
