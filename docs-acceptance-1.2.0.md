# v1.2.0 — acceptance record

Accepted implementation: 0dc00aa005b181b3c7c78b02591b4327f3e21169. Owner authorized main promotion and v1.2.0 tag on 2026-12-11. Evidence below is owner-supplied, not agent remote execution.

- Windows Local feature branch tracks origin at accepted implementation, clean, VERSION 1.2.0.
- Oracle Ubuntu 22.04.5 ARM64: 12 Bash syntax checks, 15 WordPress Python tests, 5 Node policy tests, 10 Node regression tests, terminal menu and isolated installer/reinstall/updater-manifest fixtures PASS. Candidate /tmp/cr-server-tools-v120-YN1w8j.
- Actual pinned installer upgraded cr-web 1.1.2 to 1.2.0; existing config file checksums unchanged; system Node 22.23.4 and npm 10.9.9 unchanged. Backup /var/backups/cr-server-tools/20261211-044603-9d6VIl; evidence /var/backups/cr-server-tools/qualification-20261211-044602.
- Menu: four legacy websites and Application Services (0). All four public URLs returned HTTP 200 (corewoo, ohokafc, qrorder-central, qrorder-store under crinfinity.com). QR Orders Store ServiceControl timer scheduled; last execution success not verified.
- Release scope: tool upgrade and legacy compatibility accepted. Real runtime installation, Node application prepare/publish/rollback and actual HTTPS proxy qualification NOT_RUN. No executable changes in promotion metadata commit. First deployment will qualify CR Notification Bridge.

Repeat Windows Local Sync to promoted main before application deployment. No server reinstall required for documentation-only promotion.
