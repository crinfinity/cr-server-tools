#!/usr/bin/env bash
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
source "$ROOT/lib/cr-web/ui.sh"
# Exercise the real menu function without touching an actual service.
cr_web_clear() { :; }
cr_ui_header() { :; }
cr_ui_panel_open() { :; }
cr_ui_item() { :; }
cr_ui_prompt() { printf -v "$1" '%s' 0; }
calls=()
cr_web_service_run() { calls+=("$*"); }
cr_web_service_menu cr-notification-bridge
[[ ${#calls[@]} -eq 1 && ${calls[0]} == 'status cr-notification-bridge' ]]
echo 'PASS Node service menu passes selected ID to status.'
