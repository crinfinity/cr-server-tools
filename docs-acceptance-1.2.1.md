# v1.2.1 — Node Service Setup Wizard acceptance

Accepted implementation: 125c32e10b42ede7a044305c5256966470d9f81e (feature/v1.2.1-node-wizard). Previous main: aa8f17993333c1bbdacd0371ed0f3ab4838133e6. Owner explicitly authorized fast-forward promotion, release metadata, tag and GitHub release on 2026-12-12. The promotion changes documentation only relative to the accepted implementation; VERSION, installer/updater manifest, runtime code and test files remain identical.

## Evidence

- GitHub [Linux qualification run 48731553150](https://github.com/crinfinity/cr-server-tools/actions/runs/48731553150): completed success; 15 WordPress + 5 Node policy + 10 Node engine + 18 Wizard Python tests, both shell fixtures and syntax validation PASS.
- Owner Windows Local output: exact accepted feature revision, tracking origin, clean status output, VERSION 1.2.1.
- Owner Oracle offline transcript: aarch64, Python 3.10.12, systemd 249.11; exact accepted source and clean status guards passed. `sudo bash tests/qualify.sh`: 48/48 Python tests, terminal menu and isolated installer/reinstall/updater fixtures PASS; syntax checks passed. Installed cr-web 1.2.0, system Node v22.23.4 and npm 10.9.9 unchanged; isolated node-v24.24.0-linux-arm64 already present. Evidence log retained by owner privately (qualification.log). No real host installation or site modification in these fixtures.
- Bridge P06-B source 5e69350b8cc09e631c675a160ff05fbbfbbe06a2 passed its own CI 164/164 and owner Windows Local V7 migration qualification. These checks are not Oracle deployment evidence.

## Release scope and remaining gates

This release accepts the Wizard implementation and offline qualification, not actual Oracle installation or end-to-end Node/OLS operation. Sync Windows to the promoted main and verify clean state; use the existing 1.2.0 pinned updater, preserve configuration and system/isolated Node runtimes, verify existing websites before/after. No runtime installation needed. Actual Wizard setup, OLS reload/proxy security, deploy key, ARM64 application build, credential injection, external health, boot activation and application-specific Webhook live qualification remain separate gates. No Notification Bridge deployment, real Webhook registration or production activation authorized by this release. Preserve existing site data and credentials; do not publish private server paths or secret values.
