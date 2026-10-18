#!/usr/bin/env bash
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export CR_WEB_INSTALL_ROOT="$TMP/install" CR_WEB_CONFIG_ROOT="$TMP/etc/cr-web" CR_WEB_BACKUP_ROOT="$TMP/backups" CR_SERVER_TOOLS_SOURCE_ROOT="$ROOT" NO_COLOR=1
export CR_WEB_NO_MAIN=1
source "$ROOT/install.sh"
unset CR_WEB_NO_MAIN
# Fixture install never invokes the system package manager.
install_base_dependencies() { return 0; }
main > "$TMP/install.log" 2>&1 || { tail -n 20 "$TMP/install.log"; exit 1; }
[[ -f "$TMP/install/lib/cr-web/project.py" && -f "$TMP/install/lib/cr-web/jobs.sh" && -f "$TMP/install/lib/cr-web/ui.sh" ]]
[[ "$("$TMP/install/sbin/cr-web" --version)" == "$(tr -d '\r\n' < "$ROOT/VERSION")" ]]
printf 'kept profile bytes\n' > "$TMP/etc/cr-web/sites.d/kept.conf"
BEFORE=$(sha256sum "$TMP/etc/cr-web/sites.d/kept.conf")
main > "$TMP/reinstall.log" 2>&1 || { tail -n 20 "$TMP/reinstall.log"; exit 1; }
[[ "$BEFORE" == "$(sha256sum "$TMP/etc/cr-web/sites.d/kept.conf")" ]]
# The updater's pinned manifest includes every runtime addition.
source "$ROOT/lib/cr-web/update.sh"
for path in lib/cr-web/project.py lib/cr-web/project.sh lib/cr-web/jobs.sh lib/cr-web/ui.sh; do
 cr_web_update_release_files | grep -Fxq "$path"
done
printf '0\n' | "$TMP/install/sbin/cr-web" > "$TMP/menu.txt"
grep -q 'CR WEB / WEBSITES' "$TMP/menu.txt"
if grep -q $'\033' "$TMP/menu.txt"; then echo 'ANSI leaked into log'; exit 1; fi
printf 'PASS isolated CR Web install/reinstall, installed CLI, retained profile, updater manifest and plain menu.\n'
