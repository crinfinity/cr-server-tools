# 1.2 Node Service adapter

The first new adapter is an opt-in Node HTTP service with a single loopback listener owned by its systemd MainPID. This is not a general container manager, tenant platform, cluster manager, arbitrary shell runner, or CyberPanel website provisioner. WordPress schema 1, its private theme release workflow, deploy keys, and ServiceControl timers are unchanged. No automatic adoption or migration of existing websites. Use separate dedicated build and runtime Linux accounts (distinct non-root UIDs and primary groups, no sudo privileges, no shared memberships with other application users), created by the operator before registration. Minimum Python 3.9, GNU tar, curl, Git, SSH, sudo, iproute2/ss and systemd with LoadCredential support (>=247). Ubuntu 22.04 ARM64 and x64 are the intended targets; actual host qualification remains required.

## Upgrade from 1.1.x

Important: the installed 1.1.x updater has a fixed old release-file manifest; it cannot retrieve the new Python modules. Do not point the old updater at 1.2.0. The first transition must use the reviewed, immutable full 1.2 checkout and its installer. Before any install, run the offline qualification below from a temporary source directory, record the installed version and compare configuration hashes. No actual server installation is authorized by this feature branch. Once accepted, use the pinned checkout's `sudo bash install.sh` with normal installed paths. The installer backs up the prior tool files, now invokes its existing rollback helper on install/post-install failure, and retains website config/deploy keys. Later 1.2 updates include the new modules/template and Python syntax/import validation. Do not merge this candidate or advertise legacy self-update compatibility until the transition is qualified. No global Node replacement.

Offline qualification (root on disposable Linux or isolated fixture directories; no real application service or network credentials):
```bash
set -e
for f in install.sh bin/cr-web lib/cr-web/*.sh; do bash -n "$f"; done
python3 -B -c 'import ast,pathlib; [ast.parse(p.read_text()) for p in pathlib.Path("lib/cr-web").glob("*.py")]'
python3 -B tests/test-project.py
python3 -B tests/test-service-policy.py
python3 -B tests/test-service.py
bash tests/test-menu.sh
bash tests/test-install-workflow.sh
```
Run fixture tests as root to exercise ownership and installer paths. Existing test-install-workflow redirects install/config/backup roots and overrides package installation. Never run a real install as part of the test command. Expect 15 existing Python WordPress tests, 15 new Python tests, two shell fixtures; count actual results. Verify working tree clean after testing (use -B). Current development evidence: Python 3.13.5 root x64 sandbox, GNU tar 1.35, 15/15 new tests PASS, four exact Git blobs verified. The unchanged Stop/atomic/load helpers were staged separately from project.py in the sandbox; the complete WordPress project and shell installer/menu tests were not executed because GitHub terminal clone/download unavailable. Actual systemd, ARM64 runtime installation, npm builds, remote Git/SSH authentication, TLS/OLS and existing site qualification NOT_RUN. Subsequent owner Oracle qualification and tool upgrade PASS are recorded in [acceptance evidence](docs-acceptance-1.2.0.md); real Node application deployment remains pending.

## Layout and separation

| Purpose | Path |
| --- | --- |
| Node versions | /opt/cr-runtime/node-vX.Y.Z-linux-arm64 (or x64) |
| Settings registry | /etc/cr-web/services.d/ID.json |
| Non-secret environment file | /etc/cr-web/services.d/ID.env |
| Credential source files | /etc/cr-web/services.d/ID.credentials/NAME |
| Prepared releases | /opt/cr-web-services/ID/releases/COMMIT |
| Active code | /opt/cr-web-services/ID/current |
| Root-only receipts and state | /opt/cr-web-services/ID/receipts and state.json |
| Application data | /var/lib/cr-web-apps/ID |
| Unit | /etc/systemd/system/cr-web-node-ID.service |

Do not put source, node_modules, SQLite, token files or private keys in a website document root. Existing /etc/cr-web/sites.d and projects.d are unchanged. Node registration is data-only JSON; schema is distinct from WordPress settings, and no executable config hooks are accepted. Duplicate service port, domain and dedicated account names rejected. IDs are lowercase letters/digits/hyphens. Settings cannot be replaced by configure; runtime version/branch changes need a reviewed profile migration (not implemented in this candidate). Do not manually modify receipts to bypass that gate. Service adapter intentionally requires the normal /etc/cr-web config root, unlike the legacy fixture/install path overrides.

## Isolated runtime

Run `cr-web service runtime-list` to inspect isolated runtime directories, not global Node. Select an exact approved version (22, 24 or 26 major) and independently obtain the official archive SHA-256 for the host architecture from Node release checksums, preferably verify signed release manifest before use. Example:
```bash
cr-web service runtime-install v24.24.0 APPROVED_64_HEX_SHA256
```
The checksum placeholder is not a valid checksum. Download over HTTPS from nodejs.org, verify exact supplied SHA-256, validate tar paths/types/links, extract privately, reject escaping symlinks and existing target, atomically install. Never overwrite /usr/bin/node, npm, existing runtime or global PATH. No automatic runtime upgrade/removal. Runtime must contain the expected node executable; actual version is checked as the build user before prepare/publish. Use the version allowed by the application package engines. No runtime files or credentials committed.

## Register and prepare

Copy the generic template from /usr/local/share/cr-server-tools/templates/node-service.example.json (or the source templates directory), adapt as private JSON and set actual domain, dedicated accounts, SSH repo, branch, approved runtime, package directories, named npm qualification/build script, relative entry, simple application flags, loopback port, health path, HTTPS requirement and credential names. The first package directory is "."; additional directories have their own package.json/package-lock.json. No plaintext secrets in JSON. No root shell hooks, arbitrary commands or arbitrary unit directives. Use operator-reviewed source only. App must be compatible with private immutable deployment and provide a stable non-sensitive HTTP 200 readiness response, with no redirect, only after it is ready.

Create a read-only repo deploy key under the build account's home, at .ssh/ID_deploy, mode 0600, owner build user, and establish the verified GitHub host key in that account's known_hosts. Do not disable host verification; no deploy key content is stored by CR Web. Reuses the existing key naming and SSH policy pattern; a dedicated Node key is not a WordPress key. Actual key creation/registration is an operator step.

Create a root-owned 0600 ID.env (can be empty), plus each required root-owned 0600 credential file, directory 0700. Only non-secret application configuration in .env; systemd LoadCredential provides private copies to runtime user. The app should read STATE_DIRECTORY for data or be configured with an explicit application-specific state directory path via ID.env. Never log secret values. The separate build user never receives these files. 
```bash
cr-web service configure example /PRIVATE/SETTINGS.json
cr-web service prepare example APPROVED_40_HEX_COMMIT
cr-web service status example
```
Prepare requires the exact current configured branch tip (full approved SHA); no reset, push, force or pull of a live repo. Builds in disposable private source as the dedicated unprivileged build user with isolated runtime PATH. Run locked npm ci --ignore-scripts and low-severity audit in each declared package directory, then named package script (must perform the app's full qualification/build). Require Git clean and build entry. Export archive under build UID to root-only destination, validate paths/links/types and size before extraction, omit .git and .env files, freeze root-owned code readable only by dedicated runtime group. Receipt includes exact settings, commit, Node executable digest and all release paths/file hashes/modes/symlink targets. No credentials, mutable data, build command or source writes by service account. An existing release is reused only if receipt matches. Incomplete or tampered artifacts are refused and left for inspection. No automatic cleanup/retention of accepted releases; budget disk manually. Trusted source remains a prerequisite (npm scripts execute as the build user). Does not implement a full build sandbox or lock all OS dependencies.

## Publish / service lifecycle

Before publish, back up mutable application state using the application's own supported offline/consistent procedure. Code rollback cannot reverse DB migrations or other side effects. Confirm compatibility of old/new code with retained state; do not publish irreversible migrations through this generic tool. For HTTPS, create site and SSL in CyberPanel, manually configure a site-scoped OpenLiteSpeed External App/Proxy context targeting 127.0.0.1:PORT, preserve the app's required Host and secure scheme contract; use the app's approved security design and do not open PORT externally. The adapter does not write VHost configuration, firewall, DNS, SSL, reload OLS, or create a public endpoint. These are separate operator gates.

```bash
cr-web service publish example
cr-web service health example
cr-web service enable example
cr-web service status example
cr-web service logs example
```
Publish validates receipt and runtime, refuses foreign unit or drop-ins and port conflicts, creates only the named unit if absent. Use systemd's normal daemon-reload to register a new unit; this is not an OLS restart. Atomic current symlink, service stop/start, actual MainPID single IPv4 loopback listener, internal health HTTP 200 with body, and optional HTTPS local-origin probe (curl --resolve DOMAIN:443:127.0.0.1, certificate/host verification, identical stable body). No redirect, no insecure TLS flag, no proxy environment. Health is a technical probe, not end-user authentication, external DNS, certificate renewal or security qualification. HTTPS=true requires working proxy and TLS; do not turn it off merely to bypass a failed public acceptance. App may need explicit HTTPS compatibility before deployment.

The initial publish starts but does not enable boot automatically. A previously enabled unit is disabled before switching code; restored to enabled only after successful health/receipt or verified rollback. If interrupted, receipt stays switching and subsequent publish/start/enable are refused; explicit recover stops the candidate and restores last accepted code if available, validates health, and restores previous enable state. A candidate might still be running after abrupt orchestrator death until recovery; boot activation is held while disabled. Systemd restarts are bounded. If rollback health fails, stop service and retain recovery hold. No automatic DB restoration. On a manual start/restart health failure, stop named service. Enable requires health. Rollback uses the same guarded publish path and previous commit, no data rollback.

```bash
cr-web service rollback example
cr-web service recover example
cr-web service stop example
cr-web service start example
cr-web service restart example
cr-web service disable example
```
Use rollback only after compatibility review. Recover only if phase switching, not routine restart. Keep a private backup of application state and receipts, verify no unmanaged service/port changes. Tool logging reads the selected service journal; application must sanitize its own logs, host journal retention remains operator-managed. The new UI under cr-web lists application services separately, with add, runtime and release/status/health controls. Existing numeric website actions and WordPress menus remain unchanged.

## Qualification sequence

1. Run full offline fixtures on Linux against exact candidate. Verify four original profiles and project config hashes, tool version, existing service/timer states before and after eventual approved tool upgrade; no legacy migration.
2. Check host Python, systemd, ARM64 runtime checksum and original Node/npm unchanged. Install isolated runtime only after acceptance/approval.
3. Qualify first application's own HTTPS auth/CSRF/secure cookie/reverse proxy contract and build from exact approved app SHA. Set dedicated accounts, credential files and configuration. No credentials in Git or chat.
4. Prepare, publish, check local listener, origin TLS, external HTTPS auth and access; enable at boot only when approved. Exercise controlled failure/rollback with non-production fixtures before live usage.
5. Verify existing websites and scheduled jobs independently. App-specific delivery and recovery acceptance stays in the app repository.
