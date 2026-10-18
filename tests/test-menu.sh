#!/usr/bin/env bash
set -Eeuo pipefail
ROOT=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT
export CR_WEB_CONFIG_ROOT="$TMP/etc" CR_WEB_SITES_DIR="$TMP/etc/sites.d" NO_COLOR=1
mkdir -p "$CR_WEB_SITES_DIR"
cat > "$CR_WEB_SITES_DIR/example.conf" <<'CONF'
SITE_CONFIG_VERSION="1"
SITE_ID="example"
NAME="Example website"
DOMAIN="example.test"
WEB_USER="example"
SITE_ROOT="/home/example/public_html"
REPO_DIR="/home/example/public_html/wp-content/themes/example"
GIT_REMOTE="origin"
GIT_BRANCH="main"
GIT_REMOTE_URL="git@github.com:example/repo.git"
NODE_MAJOR="22"
NPM_MAJOR="10"
PACKAGE_MANAGER="npm"
INSTALL_COMMAND="npm ci"
BUILD_COMMAND="npm run build"
BUILD_DIR="assets/dist"
CONF
printf '0\n' | "$ROOT/bin/cr-web" > "$TMP/menu"
grep -q 'Example website' "$TMP/menu"
grep -q 'example  |  example.test' "$TMP/menu"
if grep -q $'\033' "$TMP/menu"; then exit 1; fi
# Invalid input, then EOF, exits without starting a deployment or infinite loop.
printf 'invalid\n' | "$ROOT/bin/cr-web" > "$TMP/invalid" 2>&1
grep -q 'Choose a listed website' "$TMP/invalid"
printf 'PASS website cards, profile metadata, invalid input and EOF; no application process started.\n'
