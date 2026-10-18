#!/usr/bin/env bash
# Presentation only. No profile, service or application mutations.
cr_ui_color() { [[ -t 1 && -z "${NO_COLOR:-}" && "${TERM:-dumb}" != dumb ]] && printf '\033[%sm' "$1"; return 0; }
cr_ui_clean() { printf '%s' "$*" | LC_ALL=C sed 's/[[:cntrl:]]//g'; }
cr_ui_width() {
    local w="${COLUMNS:-}"
    if [[ -z "$w" && -t 1 ]]; then w=$(tput cols 2>/dev/null || true); fi
    [[ "$w" =~ ^[0-9]{1,4}$ ]] || w=80
    ((w>96)) && w=96; ((w<44)) && w=44
    printf '%s' "$w"
}
cr_ui_height() {
    local h="${LINES:-}"
    if [[ -z "$h" && -t 1 ]]; then h=$(tput lines 2>/dev/null || true); fi
    [[ "$h" =~ ^[0-9]{1,4}$ ]] || h=60
    printf '%s' "$h"
}
cr_ui_compact() { (( $(cr_ui_height)<=46 )); }
cr_ui_charset() {
    if [[ "${LC_ALL:-${LC_CTYPE:-${LANG:-}}}" == *[Uu][Tt][Ff]* ]]; then
        CR_UI_TL=╭ CR_UI_TR=╮ CR_UI_BL=╰ CR_UI_BR=╯ CR_UI_H=─ CR_UI_V=│
    else CR_UI_TL=+ CR_UI_TR=+ CR_UI_BL=+ CR_UI_BR=+ CR_UI_H=- CR_UI_V='|'; fi
}
cr_ui_repeat() { local n="$1" char="$2"; while ((n-->0)); do printf '%s' "$char"; done; }
cr_ui_rule() { cr_ui_repeat "$(cr_ui_width)" '-'; printf '\n'; }
cr_ui_border() {
    local left="$1" right="$2"; cr_ui_color 90
    printf '%s' "$left"; cr_ui_repeat "$(( $(cr_ui_width)-2 ))" "$CR_UI_H"; printf '%s\n' "$right"; cr_ui_color 0
}
cr_ui_render_line() {
    local content="$1" style="${2:-}" cap=$(( $(cr_ui_width)-4 ))
    cr_ui_color 90; printf '%s ' "$CR_UI_V"; cr_ui_color 0
    [[ -z "$style" ]] || cr_ui_color "$style"
    printf '%s' "$content"; cr_ui_color 0
    printf '%*s' "$((cap-${#content}))" ''
    cr_ui_color 90; printf ' %s\n' "$CR_UI_V"; cr_ui_color 0
}
cr_ui_text() {
    local rest part cap style="${2:-}"
    rest=$(cr_ui_clean "${1:-}"); cap=$(( $(cr_ui_width)-4 ))
    if [[ "${CR_UI_PANEL_OPEN:-0}" != 1 ]]; then printf '  %s\n' "$rest"; return 0; fi
    while ((${#rest}>cap)); do
        part=${rest:0:cap}
        if [[ "$part" == *' '* && -n "${part% *}" ]]; then part=${part% *}; fi
        cr_ui_render_line "$part" "$style"
        rest=${rest:${#part}}; rest=${rest# }
    done
    cr_ui_render_line "$rest" "$style"
}
cr_ui_panel_close() {
    if [[ "${CR_UI_PANEL_OPEN:-0}" == 1 ]]; then
        cr_ui_text ''; cr_ui_border "$CR_UI_BL" "$CR_UI_BR"; CR_UI_PANEL_OPEN=0
    fi
    return 0
}
cr_ui_panel_open() {
    cr_ui_panel_close; cr_ui_charset; printf '\n'
    cr_ui_border "$CR_UI_TL" "$CR_UI_TR"; CR_UI_PANEL_OPEN=1; CR_UI_PANEL_ITEMS=0
    cr_ui_text "$1" '1;36'; cr_ui_text ''
}
cr_ui_header() {
    local title="$1" subtitle; shift
    cr_ui_panel_close; cr_ui_charset
    cr_ui_border "$CR_UI_TL" "$CR_UI_TR"; CR_UI_PANEL_OPEN=1
    cr_ui_text "$title" '1;36'
    for subtitle in "$@"; do [[ -z "$subtitle" ]] || cr_ui_text "$subtitle"; done
    CR_UI_PANEL_OPEN=0; cr_ui_border "$CR_UI_BL" "$CR_UI_BR"
    return 0
}
cr_ui_section() {
    cr_ui_panel_close; printf '\n'; cr_ui_color '1;36'
    printf '  %s\n' "$(cr_ui_clean "$1")"; cr_ui_color 0
    printf '\n'
}
cr_ui_card() {
    [[ "${CR_UI_PANEL_ITEMS:-0}" == 0 ]] || cr_ui_text ''
    CR_UI_PANEL_ITEMS=$(( ${CR_UI_PANEL_ITEMS:-0}+1 ))
    cr_ui_text "  [$1] $(cr_ui_clean "$2")" '1;37'
    [[ -z "${3:-}" ]] || cr_ui_text "      $(cr_ui_clean "$3")"
    return 0
}
cr_ui_item() {
    [[ "${CR_UI_PANEL_ITEMS:-0}" == 0 ]] || cr_ui_text ''
    CR_UI_PANEL_ITEMS=$(( ${CR_UI_PANEL_ITEMS:-0}+1 ))
    cr_ui_text "  [$1] $(cr_ui_clean "$2")" '1;37'
    if [[ -n "${3:-}" ]] && ! cr_ui_compact; then cr_ui_text "      $(cr_ui_clean "$3")"; fi
    return 0
}
cr_ui_field() { cr_ui_text "$(printf '%-12s %s' "$1" "$(cr_ui_clean "${2:-}")")"; }
cr_ui_prompt() {
    cr_ui_panel_close; printf '\n'
    read -r -p '  Choose > ' "$1"
}

cr_web_header() { cr_ui_header "${1:-$CR_WEB_APP_NAME}"; }
cr_web_hr() { cr_ui_rule; }
cr_web_info() { cr_ui_color 36; printf '[INFO]'; cr_ui_color 0; printf ' %s\n' "$*"; }
cr_web_pass() { cr_ui_color 32; printf '[PASS]'; cr_ui_color 0; printf ' %s\n' "$*"; }
cr_web_warn() { { cr_ui_color 33; printf '[WARN]'; cr_ui_color 0; printf ' %s\n' "$*"; } >&2; }
cr_web_fail() { { cr_ui_color 31; printf '[FAIL]'; cr_ui_color 0; printf ' %s\n' "$*"; } >&2; }

cr_web_main_menu() {
    local files=() f n selection id domain label
    while true; do
        cr_web_clear; cr_ui_header 'CR WEB / WEBSITES' "$(cr_web_version)  |  setup - releases - health"
        files=(); while IFS= read -r f; do [[ -z "$f" ]] || files+=("$f"); done < <(cr_web_site_files)
        cr_ui_panel_open "WEBSITES (${#files[@]})"
        if ((${#files[@]}==0)); then cr_ui_text 'Add a website to begin.'; fi
        for n in "${!files[@]}"; do
            f=${files[n]}; label=$(cr_web_site_label "$f")
            id=$(basename "$f" .conf)
            domain=$(sed -n 's/^DOMAIN="\([^"]*\)"$/\1/p' "$f")
            cr_ui_card "$((n+1))" "$label" "$id  |  $domain"
        done
        cr_ui_panel_open MANAGER
        cr_ui_item a 'Add website' 'Guided profile and repository access setup'
        cr_ui_item u 'Update CR Server Tools'
        cr_ui_item 0 Exit
        cr_ui_prompt selection || return 0
        case "$selection" in
            0|q) return 0;;
            a|A) cr_web_wizard_add_site; cr_web_pause;;
            u|U) cr_web_update_menu_action;;
            *)
                if [[ "$selection" =~ ^[1-9][0-9]*$ ]] && ((selection<=${#files[@]})); then
                    cr_web_site_load "${files[selection-1]}" && cr_web_site_menu
                else cr_web_warn 'Choose a listed website, a, u or 0.'; fi;;
        esac
    done
}
cr_web_site_menu() {
    local action
    while true; do
        cr_web_clear; cr_ui_header "$NAME" "$(cr_web_version)  |  $SITE_ID" "Domain: $DOMAIN  |  User: $WEB_USER"
        cr_ui_panel_open 'PROJECT WORKFLOW'
        cr_ui_item 1 'Setup / configure project'
        cr_ui_item d 'Deploy latest' 'Prepare + publish; validates website health'
        cr_ui_item 2 'Prepare release only'
        cr_ui_item 3 'Publish prepared release'
        cr_ui_item 4 'Status / health / resume'
        cr_ui_item 5 'Rollback code release' 'Database and shared configuration retained'
        cr_ui_panel_open OPERATIONS
        cr_ui_item 6 'Scheduled jobs' 'ServiceControl timer and recent log'
        cr_ui_item 7 'Realtime / Push' 'Open the linked cr-realtime target'
        cr_ui_item 8 'Advanced tools' 'Git / deploy key / Node / legacy deploy'
        cr_ui_item 0 Back
        cr_ui_prompt action || return 0
        case "$action" in
          0|q) return;;
          d) cr_web_project_run deploy; cr_web_pause;;
          1) cr_web_project_configure; cr_web_pause;;
          2) cr_web_project_run prepare; cr_web_pause;;
          3) cr_web_project_run publish; cr_web_pause;;
          4) cr_web_project_menu;;
          5) cr_web_project_run rollback; cr_web_pause;;
          6) cr_web_jobs_menu;;
          7) cr_web_project_realtime; cr_web_pause;;
          8) cr_web_site_advanced_menu;;
          *) cr_web_warn 'Choose a listed action or d for deploy.';;
        esac
    done
}
