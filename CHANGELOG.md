# CR Server Tools changelog

## 1.2.8 - Retain existing OLS system VirtualHost names
- Apply new website-domain restrictions only to newly added VirtualHosts. Preserve existing system/template VirtualHost names and counts from the authenticated original snapshot; the byte-preserving residue check remains mandatory. Reject additions that duplicate or remove old hosts.
- Preserve original line contents and order while accepting CRLF/LF and terminal newline differences caused by appending a new host. Recognize multi-word existing listener names such as SSL IPv6, and add regressions for terminal newline, all three observed listeners, and an existing non-domain system host. Oracle diagnostic located the 1.2.7 false rejection in baseline host enumeration. No change to receipt, vhost path ownership requirements or gateway behavior.

## 1.2.7 - Additive CyberPanel website registration gate
- Preserve the original R2 receipt and both original/candidate VHost checks. When the shared OLS main config changes, authenticate the exact saved main snapshot and accept only standard new CyberPanel VirtualHost blocks and their own direct listener maps; removing additions must recover every original line. Reject existing-line drift, duplicate or redirected mappings, wildcard/unknown directives and missing or untrusted snapshots.
- Validate each newly registered site path with the existing trusted OLS config helper. No receipt rewriting, service restart, gateway source change, global configuration edit, or bypass. Owner observed exactly this drift when adding PawTraite.
- Pure Windows policy fixtures cover the observed three maps and standard block, unchanged baseline, and negative mutations; full Linux qualification and real Oracle Prepare remain separate.

## 1.2.6 - Node service menu status hotfix
- Forward the selected service ID to the existing read-only status command when opening the Node service menu. Fix the misleading Invalid service ID banner observed on Oracle while Health check passed.
- Add an offline regression invoking the actual menu with a stubbed service runner. No changes to release, health, credentials, configuration, runtime, or service operations. Oracle update and visual acceptance remain operator-controlled.

## 1.2.5 — Bridge PHP Gateway R3 compatibility candidate
- Keep the original verified R2 receipt and all ownership/configuration/credential checks. Accept only exact R3 source with its own private runtime receipt bound to the original receipt; R3 re-runs all 81 legacy cases plus 59 Passkey ingress cases (140 total), including normalized headers and HTTP/2. The runtime matrix is not claimed PASS by offline fixtures.
- Add one narrowly scoped stopped-service gateway transition and exact R2 restoration, reusing immutable prepared Bridge release artifacts. No new VHost, credentials, service unit or release engine. Passkeys flag requires verified R3 and compatible immutable code; existing rollback remains available with flag off. No production change in this candidate.

## 1.2.4 — Verified PHP gateway adoption candidate
- Adopt the existing, operator-qualified R2 PHP gateway only: validate its private receipt, exact gateway source hash, original/current VHost and main configuration digests, restored prior OLS receipt, credential equality, dedicated PHP account/group, permissions and absence of the current key in OLS configuration copies.
- Require the gate for prepare, publish, rollback, start, restart and enable for the PHP gateway; stop the old proxy wizard from changing the retained gateway or credentials. Preserve existing OLS and WordPress paths.
- The owner reported 81/81 real HTTP/security checks on Oracle, credential isolation and legacy site health 4/4. Normalized authentication permits an authenticated value retained by LSAPI; raw duplicate cardinality is not guaranteed. This is a narrow adoption adapter, not a general-purpose PHP gateway installer. Actual application build/publish, external browser and provider acceptance remain pending.

## 1.2.3 — OpenLiteSpeed runtime validation hotfix candidate
- Handle only the four observed legacy OLS warnings from the working Oracle baseline, including warning-only exit 1. Check diagnostic content even at exit 0; reject all unknown output and newly introduced warnings.
- Validate the baseline before modifying configuration; preserve the warning baseline in the receipt, support recovery of a v1.2.2 interrupted receipt, and keep strict reload and real proxy probes. Store private redacted validation diagnostics and report original/recovery failure separately.
- Offline tests cover warning classification, new warning rejection, error at exit 0, private diagnostics and recovery with warning-only exit 1. Actual OLS acceptance remains pending.

## 1.2.2 — CyberPanel compatibility hotfix candidate
- Recognize and retain only the exact observed five-rule CyberPanel sensitive-file denial heredoc; continue rejecting unknown, modified, incomplete or duplicate rewrite blocks.
- Qualify all five denied paths at root and nested URLs through the actual HTTPS proxy before publish; the disposable upstream returns 418 for these paths, so its rejection cannot be mistaken for an OLS 403.
- Add sanitized Oracle OLS 1.9.3 regression fixture and negative tests. Retain existing setup drafts, credentials, ACME/SSL, backup/recovery and release engine. No Oracle runtime acceptance claimed.

## 1.2.1 — 2026-12-12
- Replace manual JSON-only Node service menu with resumable guided setup, installed runtime and unused CyberPanel website discovery, isolated accounts and read-only deploy key verification, pinned repo templates, hidden credentials and explicit pre-publish corrections.
- Add guarded site-scoped OLS reverse proxy and per-VHost throttle setup, private backup/receipt, real non-root header/TLS/redirect/no-cache probe, rollback/key rotation and fail-closed publish gate for wizard-managed profiles.
- Preserve WordPress and v1.2.0 release engine, existing runtime files and updater manifest. Add offline qualification script and Wizard failure-path fixtures; GitHub CI and owner Oracle ARM64 offline qualification: 48/48 Python tests and both shell fixtures PASS. Windows candidate sync PASS. See [acceptance evidence](docs-acceptance-1.2.1.md). Installed tool upgrade, real Wizard and OLS/Node deployment acceptance pending.

## 1.2.0

- Add isolated checksum-pinned Node runtimes on ARM64/x64; leave system Node/npm untouched.
- Add separate data-only Node service settings, dedicated build/runtime users, private immutable releases and root-owned artifact receipts, guarded systemd publish/rollback/recovery, listener and HTTPS origin health checks.
- Extend CR Web menu/CLI with Application Services, runtime manager and service controls. No automatic CyberPanel/VHost changes or legacy adoption.
- Extend install/update manifests and validation; use existing installer rollback on failure. First upgrade from 1.1.x requires a full pinned checkout installer, not the old manifest-based updater.
- 15/15 new isolated tests PASS in sandbox; subsequent Oracle Linux regression (30/30), menu and installer fixtures, actual tool upgrade and legacy HTTP health PASS per owner evidence. Real Node service deployment remains NOT_RUN.

## 1.1.2 — 2026-10-18

- Fix WordPress parent-walking CLI bootstrap under private symlink releases using a site-scoped wp-load.php alias in the releases parent; retain actual WordPress files/configuration.
- Bootstrap provisioned on publish and scheduled-job installation, with an explicit repair action for already published websites.
- Scheduled jobs shows the latest tick result/exit status as well as timer active state. An active schedule no longer implies a successful worker run.


## 1.1.1 — 2026-10-18

- Framed website/manager/workflow/operations groups, spaced choices, width wrapping and compact descriptions for short terminals. Scheduled jobs and project status use separate subscreens; numeric job actions retain i/l aliases. Scheduler/application behavior is unchanged.

## 1.1.0 — 2026-10-18

- Interactive website dashboard, terminal colors, responsive header, grouped actions and guided Add Website sections. Redirected output and NO_COLOR remain plain text.
- Opt-in WordPress theme + Composer + Vite workflow: root-owned project settings and operation receipts, per-site lock, clean Git source, private builds and exact source/runtime/build identity.
- Verified WP-CLI 2.12.0 installation, explicit PHP CLI, locked Composer/npm dependencies, high-severity npm audit gate, PHP syntax and Vite asset checks.
- Prepared runtime artifact hashes, release reuse, atomic theme symlink, private .env, origin HTTP 403 rule probe, first setup of language/timezone/permalinks, HTTPS health and code rollback.
- Explicit ServiceControl systemd timer for configured websites; approximately 60-second due-check, not a 60-second Central heartbeat.
- Optional link to cr-realtime for named PHP worker reload after code deployment.
- Existing schema-1 website profiles and the previous Git/npm workflow remain available under Advanced tools. Existing live sites are not automatically adopted.
- First adapter scope is WordPress themes with Composer and Vite. Other stacks and CyberPanel website creation are future adapters.

Tool/source checks do not constitute acceptance on Oracle, real WordPress/MySQL, Realtime/Push, Merchant App or a physical printer.

### 1.2.0 acceptance — 2026-12-11
- Owner Oracle qualification: 30/30 Python tests, Bash syntax, terminal and installer fixtures PASS. Installed upgrade, configuration checksum preservation, original Node/npm and four HTTP 200 sites verified by owner. See docs-acceptance-1.2.0.md. Real Node service deployment remains pending.
