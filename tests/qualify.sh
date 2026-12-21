#!/usr/bin/env bash
# Offline root fixtures; no real service, network keys or host install.
set -Eeuo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
for f in install.sh bin/cr-web lib/cr-web/*.sh; do bash -n "$f"; done
python3 -B -c 'import ast,pathlib; [ast.parse(p.read_text()) for p in pathlib.Path("lib/cr-web").glob("*.py")]'
python3 -B tests/test-project.py
python3 -B tests/test-service-policy.py
python3 -B tests/test-main-config-additions.py
python3 -B tests/test-service.py
python3 -B tests/test-service-wizard.py
bash tests/test-menu.sh
bash tests/test-service-menu.sh
bash tests/test-install-workflow.sh
echo "CR SERVER TOOLS QUALIFICATION PASS"
