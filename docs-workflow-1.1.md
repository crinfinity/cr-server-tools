# Website project workflow

Use `cr-web` and select a website. The first adapter supports an existing WordPress installation and a Git theme with Composer and Vite; it does not provision DNS, a database, or a CyberPanel website.

1. Setup/configure the project. Profiles in `/etc/cr-web/sites.d` stay compatible. Per-site project settings live separately in `/etc/cr-web/projects.d`.
2. Prepare release: clean private source, expected Git origin, fast-forward-compatible remote commit; PHP CLI and Node/npm profile checks; Composer platform requirements and locked non-dev install without plugins/scripts; application PHP syntax; npm ci/audit/build; Vite references and runtime artifact hashes.
3. Publish: reuse or create the shared private .env, prove that a readable synthetic private file receives HTTP 403 at origin, switch only the theme symlink, perform first-time WP setup, validate theme boot/HTTPS, reload only linked PHP workers. Code is restored if publish health fails; database migrations are not reversed.
4. Status/resume uses a root-owned operation receipt. Failed build files and private logs are retained. Previous release selection changes code only.
5. Configure scheduled jobs when the application identity/activation is ready. The QR ServiceControl timer runs `cli.php --tick` using the website account and configured PHP CLI. The application decides whether Central work is due.

The optional repository `.cr-web.json` recipe is data only:

```json
{"schema":1,"kind":"wordpress-theme","theme_slug":"your-theme"}
```

No root shell hooks are accepted. Runtime secrets/paths remain in the server project settings/shared .env, outside Git. Shared runtime artifacts are not reused across unrelated users/sites; release identity includes commit, project settings and actual runtime/architecture. Further PHP/Laravel/Node adapters are not implemented by this version.

Existing Ohoka/Central directories are not automatically converted to symlink releases. Continue their existing Advanced workflow until explicitly selecting adoption in project settings. A physical theme directory is refused by default. Fresh blank WordPress setup does not take a database/site backup.

After changing `.htaccess`, a graceful OLS reload is performed before the origin protection probe. After a release/permalink change the web server is gracefully reloaded. This affects OLS reload globally but does not restart unrelated application systemd services.

Private logs/receipts: `/var/lib/cr-web/<site-id>/`. Build/runtime data: `<web-user-home>/.cr-web/<site-id>/`. Incomplete builds have a `-failed-<timestamp>` suffix and are never treated as accepted releases.

## Private release CLI bootstrap (1.1.2)

PHP resolves __DIR__ through the theme symlink. CLIs that search parent directories for wp-load.php therefore start in the private release tree rather than wp-content/themes. Each managed WordPress project now maintains a wp-load.php symlink in its releases parent, pointing to that project's real WordPress bootstrap. It is outside the public root and outside source/artifact receipts. Nothing is copied from wp-config.php; foreign aliases or physical files are refused.

Publish and job installation ensure this alias. `cr-web project cli-bootstrap SITE` repairs an existing managed deployment without rebuilding/redeploying the theme or resetting a service schedule. Existing pending writes, outbox baselines and installation identity are retained. Scheduler status reports timer state and last tick result separately. Real PHP/WordPress/heartbeat acceptance remains required after a repair.
