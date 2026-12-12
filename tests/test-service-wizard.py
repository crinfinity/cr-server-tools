"""Isolated Node setup and proxy failure-path tests; never operate on real host config."""
import hashlib
import json
import pathlib
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib/cr-web"))
import service as m
from project import Stop, atomic
from service_policy import (domain_name, environment_line, vhost_mapping, vhost_throttle,
                            proxy_config, top_blocks, SENSITIVE_FILE_DENIAL_BLOCK,
                            ols_validation_warnings)

DOMAIN = "app.example.com"
KEY = "a" * 64
MAIN = """virtualHost legacy.example.com {
  vhRoot /home/legacy.example.com
  configFile $SERVER_ROOT/conf/vhosts/$VH_NAME/vhost.conf
}
virtualHost app.example.com {
  vhRoot /home/app.example.com
  configFile $SERVER_ROOT/conf/vhosts/$VH_NAME/vhost.conf
}
listener HTTPS {
  address *:443
  secure 1
}
"""
VHOST = """docRoot /home/app.example.com/public_html
rewrite {
  enable 1
  autoLoadHtaccess 1
}
context /.well-known/acme-challenge {
  location /home/app.example.com/public_html/.well-known/acme-challenge
  allowBrowse 1
  rewrite {
    enable 0
  }
}
module cache {
  enableCache 1
}
"""


# Derived from the owner-observed OLS 1.9.3 CyberPanel VHost; identifiers anonymized.
CYBERPANEL_REWRITE = r"""rewrite  {
  enable                  1
  autoLoadHtaccess        1
  rules                   <<<END_rules
# BEGIN CyberPanel sensitive-file denials
RewriteRule (^|/)\.env - [F,L]
RewriteRule (^|/)\.git(/|$) - [F,L]
RewriteRule (^|/)\.htpasswd$ - [F,L]
RewriteRule (^|/)\.user\.ini$ - [F,L]
RewriteRule (^|/)\.htaccess$ - [F,L]
# END CyberPanel sensitive-file denials
  END_rules
}
"""
CYBERPANEL_VHOST = VHOST.replace(
    "rewrite {\n  enable 1\n  autoLoadHtaccess 1\n}\n", CYBERPANEL_REWRITE
) + """scripthandler  {
  add                     lsapi:fixture php
}
extprocessor fixture {
  type                    lsapi
  address                 UDS://tmp/lshttpd/fixture.sock
}
vhssl  {
  keyFile                 /etc/letsencrypt/live/app.example.com/privkey.pem
  certFile                /etc/letsencrypt/live/app.example.com/fullchain.pem
  certChain               1
  sslProtocol             24
}
"""


# Exact warning forms observed with the original, working Oracle OLS 1.9.3 config.
OLS_WARNINGS = """2026-12-12 02:02:20.301848 [WARN] [PlainConf] [httpServerConfig:] Not support [autossl 1] in file /usr/local/lsws/conf/httpd_config.conf:20
2026-12-12 02:02:20.301894 [WARN] [PlainConf] [httpServerConfig:] Not support [acmeemail admin@cyberpanel.net] in file /usr/local/lsws/conf/httpd_config.conf:21
2026-12-12 02:02:20.304948 [WARN] [617899] [config:server:vhosts:vhost:Example] Uid of /usr/local/lsws/Example/html/ is 0, smaller than minimum requirement 11, use server uid!
2026-12-12 02:02:20.304956 [WARN] [617899] [config:server:vhosts:vhost:Example] Gid of /usr/local/lsws/Example/html/ is 65534, smaller than minimum requirement 10, use server gid!
"""


def profile():
    return dict(schema=1, kind="node-service", domain=DOMAIN, build_user="fixture-build",
                service_user="fixture-run", repository="git@github.com:example/app.git", branch="main",
                node_version="v24.24.0", packages=[".", "console"], build_script="qualify",
                entry="dist/main.js", args=["--service"], port=3792, health_path="/healthz",
                https_health=True, credentials=["console-code", "proxy-key"])


class Policy(unittest.TestCase):
    def test_domain_and_safe_environment(self):
        self.assertTrue(domain_name(DOMAIN))
        self.assertEqual(environment_line("CR_CONSOLE_ORIGIN", "https://" + DOMAIN),
                         "CR_CONSOLE_ORIGIN=https://" + DOMAIN)
        self.assertEqual(environment_line("DISCORD_TEST_GUILD_ID", "1234"), "DISCORD_TEST_GUILD_ID=1234")
        for value in ("../bad.example", "a..example", "-a.example", "example", "a.example;id"):
            self.assertFalse(domain_name(value))
        for name, value in (("PATH", "/tmp"), ("LD_PRELOAD", "/tmp/a"), ("NODE_OPTIONS", "--inspect"),
                            ("CREDENTIALS_DIRECTORY", "/tmp"), ("DISCORD_BOT_TOKEN", "private"),
                            ("API_KEY", "private"), ("ORIGIN", "x\nY=1"), ("ORIGIN", "x;id"),
                            ("INVALID-NAME", "v")):
            with self.subTest(name=name), self.assertRaises(Stop):
                environment_line(name, value)

    def test_mapping_exact_and_scope_of_throttle(self):
        self.assertEqual(vhost_mapping(MAIN, DOMAIN),
                         "/usr/local/lsws/conf/vhosts/app.example.com/vhost.conf")
        changed = vhost_throttle(MAIN, DOMAIN)
        self.assertEqual(changed.replace("  staticReqPerSec 20\n  dynReqPerSec 10\n", ""), MAIN)
        self.assertEqual(vhost_throttle(changed, DOMAIN), changed)
        self.assertIn("dynReqPerSec 10", changed)
        self.assertNotIn("dynReqPerSec", changed.split("virtualHost app.example.com")[0])
        stricter = changed.replace("dynReqPerSec 10", "dynReqPerSec 3")
        self.assertEqual(vhost_throttle(stricter, DOMAIN), stricter)

    def test_mapping_and_throttle_refuse_ambiguous_or_foreign(self):
        for value in (MAIN + MAIN, MAIN.replace("$VH_NAME/vhost.conf", "$VH_NAME/other.conf"),
                      MAIN.replace("vhRoot /home/app.example.com", "vhRoot /home/app.example.com\n  dynReqPerSec 99"),
                      MAIN.replace("vhRoot /home/app.example.com", "vhRoot /home/app.example.com\n  dynReqPerSec nope")):
            with self.subTest(value=value), self.assertRaises(Stop):
                vhost_throttle(value, DOMAIN)

    def test_proxy_preserves_nested_acme_and_removes_only_top_rewrite_cache(self):
        result = proxy_config(VHOST, DOMAIN, 3792, "X-CR-Proxy-Key", KEY)
        self.assertIn("context /.well-known/acme-challenge {\n  location", result)
        self.assertIn("  rewrite {\n    enable 0\n  }", result)
        self.assertIn("address 127.0.0.1:3792", result)
        self.assertIn("RequestHeader set X-CR-Proxy-Key \"" + KEY + "\"", result)
        self.assertIn("RequestHeader unset X-Forwarded-Proto", result)
        self.assertIn("Header set Cache-Control \"no-store\"", result)
        self.assertNotIn("autoLoadHtaccess 1", result)
        self.assertNotIn("enableCache 1", result)
        self.assertIn("RewriteCond %{HTTPS} !=on", result)

    def test_proxy_rejects_custom_context_rewrite_and_injection(self):
        for original in (VHOST + "\ncontext / {\n  type static\n}\n",
                         VHOST.replace("autoLoadHtaccess 1", "rules <<<END\nRewriteRule ^ /x\nEND"),
                         VHOST + "\ninclude /etc/private.conf\n",
                         "docRoot /tmp\n", VHOST + "\n# BEGIN CR-WEB NODE PROXY\n",
                         VHOST + "\ncontext /bad {\n"):
            with self.subTest(original=original), self.assertRaises(Stop):
                proxy_config(original, DOMAIN, 3792, "X-CR-Proxy-Key", KEY)
        for header in ("Host", "X-Forwarded-Proto", "X-CR-Console", "X-Thing\nHeader"):
            with self.subTest(header=header), self.assertRaises(Stop):
                proxy_config(VHOST, DOMAIN, 3792, header, KEY)
        with self.assertRaises(Stop):
            proxy_config(VHOST, DOMAIN, 3792, "X-CR-Proxy-Key", "bad")

    def test_cyberpanel_sensitive_denials_preserved_before_redirect(self):
        result = proxy_config(CYBERPANEL_VHOST, DOMAIN, 3792, "X-CR-Proxy-Key", KEY)
        self.assertEqual(result.count(SENSITIVE_FILE_DENIAL_BLOCK), 1)
        self.assertLess(result.index(SENSITIVE_FILE_DENIAL_BLOCK), result.index("RewriteCond %{HTTPS}"))
        self.assertNotIn("END_rules", result)
        self.assertNotIn("autoLoadHtaccess        1", result)
        self.assertIn("context /.well-known/acme-challenge", result)
        self.assertIn("  rewrite {\n    enable 0\n  }", result)
        self.assertIn("extprocessor fixture", result)
        self.assertEqual(result.split("vhssl  {")[1].split("# BEGIN CR-WEB NODE PROXY")[0].strip(),
                         CYBERPANEL_VHOST.split("vhssl  {")[1].strip())
        self.assertNotIn(SENSITIVE_FILE_DENIAL_BLOCK,
                         proxy_config(VHOST, DOMAIN, 3792, "X-CR-Proxy-Key", KEY))

    def test_cyberpanel_rejects_modified_partial_or_extra_rules(self):
        for original in (
            CYBERPANEL_VHOST.replace("[F,L]", "[L]", 1),
            CYBERPANEL_VHOST.replace(r"RewriteRule (^|/)\.env - [F,L]" + "\n", ""),
            CYBERPANEL_VHOST.replace("# END CyberPanel", "RewriteRule ^ /unsafe\n# END CyberPanel"),
            CYBERPANEL_VHOST.replace("  END_rules", "  END_rules\n  rules <<<X\n"
                                    + SENSITIVE_FILE_DENIAL_BLOCK + "\nX"),
            CYBERPANEL_VHOST.replace("  END_rules", "  END_rules\n  RewriteRule ^ /unsafe"),
            CYBERPANEL_VHOST.replace("  END_rules", "  WRONG_rules"),
        ):
            with self.subTest(original=original), self.assertRaises(Stop):
                proxy_config(original, DOMAIN, 3792, "X-CR-Proxy-Key", KEY)

    def test_sensitive_denial_probe_distinguishes_backend_and_checks_all_paths(self):
        nonce = "b" * 32
        with patch.object(m.time, "sleep"):
            with patch.object(m, "print", create=True):
                from unittest.mock import Mock
                probe = Mock(return_value="HTTP/1.1 403 Forbidden\n\nblocked")
                m.qualify_sensitive_denials(probe, nonce, KEY)
                paths = [c.args[2] for c in probe.call_args_list]
                self.assertEqual(len(set(paths)), 10)
                for name in (".env", ".git/config", ".htpasswd", ".user.ini", ".htaccess"):
                    self.assertIn("/" + name, paths)
                    self.assertIn("/" + nonce + "/" + name, paths)
                for response in ("HTTP/1.1 418 I'm a teapot\n\nrejected",
                                 "HTTP/1.1 200 OK\n\nallowed",
                                 "HTTP/1.1 403 Forbidden\n\n" + KEY):
                    with self.subTest(response=response), self.assertRaises(Stop):
                        m.qualify_sensitive_denials(Mock(return_value=response), nonce, KEY)

    def test_ols_validation_accepts_only_observed_warning_forms(self):
        expected = ["acmeemail", "autossl", "example-gid", "example-uid"]
        self.assertEqual(ols_validation_warnings(1, OLS_WARNINGS), expected)
        self.assertEqual(ols_validation_warnings(0, OLS_WARNINGS), expected)
        self.assertEqual(ols_validation_warnings(0, ""), [])
        self.assertEqual(ols_validation_warnings(1, OLS_WARNINGS.replace("617899", "123")), expected)
        self.assertEqual(ols_validation_warnings(1, OLS_WARNINGS.replace(".conf:20", ".conf:24")), expected)

    def test_ols_validation_rejects_error_unknown_or_missing_diagnostics(self):
        for code, output in (
            (1, ""), (2, OLS_WARNINGS), (-9, OLS_WARNINGS),
            (1, OLS_WARNINGS + "[WARN] Unknown directive\n"),
            (0, OLS_WARNINGS + "[ERROR] Invalid proxy\n"),
            (0, "Fatal error\n"),
            (1, OLS_WARNINGS.replace("vhost:Example", "vhost:app.example.com")),
            (1, OLS_WARNINGS.replace("autossl 1", "autossl 2")),
            (1, OLS_WARNINGS.replace("[WARN]", "[ERROR]", 1)),
            (1, OLS_WARNINGS + "unexpected trailing output\n"),
        ):
            with self.subTest(code=code, output=output), self.assertRaises(Stop):
                ols_validation_warnings(code, output)

    def test_block_parser_handles_heredoc_braces(self):
        result = top_blocks("context / {\n  extraHeaders <<<END\nHeader set X-Test {a}\nEND\n}\n")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0][0], "context /")


@unittest.skipUnless(os.name == "posix" and os.geteuid() == 0, "root-owned temporary fixtures")
class Wizard(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.config = self.root / "services.d"
        self.config.mkdir(mode=0o700)
        self.patch = patch.object(m, "CONFIG", self.config)
        self.patch.start()
        self.addCleanup(self.patch.stop)
        self.w = m.SetupWizard("fixture")
        self.w.data = {"base": profile(), "profile": profile(), "commit": "b" * 40,
                       "accounts": {"fixture-build": [111, 111], "fixture-run": [112, 112]},
                       "generated": ["proxy-key"], "env_defaults": {"APP_ORIGIN": "https://" + DOMAIN}}
        self.w.save()
        self.w.s.unit_path = self.root / "fixture.service"
        self.w.s.root = self.root / "service"
        self.w.s.current = self.w.s.root / "current"
        self.w.s.state_path = self.w.s.root / "state.json"

    def test_hidden_draft_and_receipt_not_treated_as_service_profiles(self):
        atomic(self.config / ".proxy-fixture.json", '{"phase":"switching"}')
        with tempfile.TemporaryDirectory() as tmp:
            source = pathlib.Path(tmp) / "profile.json"
            source.write_text(json.dumps(profile()))
            with patch.object(m.Service, "accounts"):
                self.w.s.configure(source)
        self.assertEqual(json.loads(self.w.s.cfg.read_text()), profile())

    def test_hidden_input_generation_and_resume_no_overwrite(self):
        with patch.object(m, "ask", side_effect=["https://" + DOMAIN, ""]), \
                patch.object(m, "choose", side_effect=["Enter privately", "Generate random 256-bit hex"]), \
                patch.object(m.getpass, "getpass", return_value="fixture-private"):
            self.w.configure_inputs(profile())
        self.assertEqual(self.w.env_path.read_text(), "APP_ORIGIN=https://" + DOMAIN + "\n")
        self.assertEqual((self.w.creds / "console-code").read_text(), "fixture-private\n")
        self.assertEqual(len((self.w.creds / "proxy-key").read_text().strip()), 64)
        original = (self.w.creds / "proxy-key").read_bytes()
        with patch.object(m, "ask") as ask_mock, patch.object(m.getpass, "getpass") as secret_mock, \
                patch.object(m, "confirm", return_value=False):
            self.w.configure_inputs(profile())
        ask_mock.assert_not_called()
        secret_mock.assert_not_called()
        self.assertEqual((self.w.creds / "proxy-key").read_bytes(), original)
        self.assertNotIn("fixture-private", self.w.path.read_text())

    def test_existing_unit_blocks_credential_changes(self):
        self.w.s.unit_path.touch()
        with self.assertRaises(Stop):
            self.w.configure_inputs(profile())
        self.assertFalse(self.w.creds.exists())

    def test_generated_accounts_are_stable_and_bounded(self):
        names = [m.account_name("a" * 40, "b"), m.account_name("a" * 40, "r"),
                 m.account_name("a" * 39 + "b", "b")]
        self.assertEqual(len(set(names)), 3)
        self.assertTrue(all(len(n) <= 31 for n in names))
        self.assertEqual(names[0], m.account_name("a" * 40, "b"))

    def test_legacy_cli_not_gated(self):
        m.wizard_gate(SimpleNamespace(site="legacy"))

    def ready_fixture(self):
        c = profile()
        atomic(self.w.env_path, "APP_ORIGIN=https://" + DOMAIN + "\n")
        self.w.creds.mkdir(mode=0o700)
        atomic(self.w.creds / "console-code", "c" * 64 + "\n")
        atomic(self.w.creds / "proxy-key", KEY + "\n")
        path = self.root / "vhost.conf"
        atomic(path, proxy_config(VHOST, DOMAIN, 3792, "X-CR-Proxy-Key", KEY))
        main = self.root / "httpd_config.conf"
        atomic(main, vhost_throttle(MAIN, DOMAIN))
        self.w.s.c = c
        self.w.s.build = SimpleNamespace(pw_name="fixture-build", pw_uid=111, pw_gid=111)
        self.w.s.service = SimpleNamespace(pw_name="fixture-run", pw_uid=112, pw_gid=112)
        receipt = {"phase": "verified", "path": str(path), "candidate": m.digest(path),
                   "credential": "proxy-key", "credential_digest": m.digest(self.w.creds / "proxy-key")}
        atomic(self.w.proxy_receipt, json.dumps(receipt))
        return path, main, receipt

    def test_publish_gate_requires_verified_unchanged_proxy(self):
        path, main, receipt = self.ready_fixture()
        with patch.object(m, "admin_vhost", return_value=path), patch.object(m, "main_config", return_value=main), \
                patch.object(m.os, "getgrouplist", side_effect=lambda _, gid: [gid]):
            m.wizard_gate(self.w.s)
            receipt["phase"] = "switching"
            atomic(self.w.proxy_receipt, json.dumps(receipt))
            with self.assertRaises(Stop):
                m.wizard_gate(self.w.s)
            receipt["phase"] = "verified"
            atomic(self.w.proxy_receipt, json.dumps(receipt))
            atomic(path, "modified")
            with self.assertRaises(Stop):
                m.wizard_gate(self.w.s)

    def test_publish_gate_rejects_changed_account_env_or_throttle(self):
        path, main, _ = self.ready_fixture()
        with patch.object(m, "admin_vhost", return_value=path), patch.object(m, "main_config", return_value=main):
            with patch.object(m.os, "getgrouplist", return_value=[0, 111]), self.assertRaises(Stop):
                m.wizard_gate(self.w.s)
            with patch.object(m.os, "getgrouplist", side_effect=lambda _, gid: [gid]):
                atomic(self.w.env_path, "LD_PRELOAD=/tmp/x\n")
                with self.assertRaises(Stop):
                    m.wizard_gate(self.w.s)
                atomic(self.w.env_path, "APP_ORIGIN=https://" + DOMAIN + "\n")
                atomic(main, MAIN)
                with self.assertRaises(Stop):
                    m.wizard_gate(self.w.s)

    def php_gateway_fixture(self):
        path, main, _ = self.ready_fixture()
        home = self.root / "homes"
        site = home / DOMAIN
        doc = site / "public_html"
        doc.mkdir(parents=True)
        private = site / ".cr-bridge-php-gateway"
        private.mkdir(mode=0o750)
        group = SimpleNamespace(gr_gid=10501, gr_mem=[])
        account = SimpleNamespace(pw_name="fixture-php", pw_uid=10501, pw_gid=10501)
        os.chown(private, 0, group.gr_gid)
        private.chmod(0o750)
        secret = private / "proxy-key"
        atomic(secret, KEY + "\n", 0o640)
        os.chown(secret, 0, group.gr_gid)
        gateway = doc / "cr-bridge-gateway.php"
        atomic(gateway, "<?php // isolated fixture\n", 0o644)
        backup = self.config / ".php-gateway-fixture.original"
        atomic(backup, CYBERPANEL_VHOST)
        atomic(path, CYBERPANEL_VHOST + "\nextUser fixture-php\nextGroup fixture-php\n# BEGIN CR-BRIDGE PHP GATEWAY\n")
        atomic(main, MAIN)
        atomic(self.w.proxy_receipt, json.dumps({"phase": "restored", "path": str(path),
                    "original": m.digest(backup), "main_original": m.digest(main)}))
        receipt = {"schema": 1, "kind": "php-gateway-lab", "phase": "verified",
                   "contract": "normalized-header-v2", "checks": 81, "domain": DOMAIN,
                   "port": 3792, "vhost": str(path), "gateway": str(gateway),
                   "credential": str(secret), "original_backup": str(backup),
                   "gateway_sha256": m.digest(gateway), "candidate": m.digest(path),
                   "main": m.digest(main), "original": m.digest(backup),
                   "credential_digest": m.digest(secret), "php_user": account.pw_name,
                   "php_gid": group.gr_gid, "normalized_observations": [
                       {"case": str(i), "pass": True, "outcome": "edge-rejected", "status": 403}
                       for i in range(22)]}
        receipt_path = m.php_gateway_receipt(self.w.site)
        atomic(receipt_path, json.dumps(receipt))
        for name, value in (("PHP_GATEWAY_HOME", home), ("PHP_GATEWAY_R2_SHA256", m.digest(gateway))):
            p = patch.object(m, name, value)
            p.start()
            self.addCleanup(p.stop)
        for p in (patch.object(m, "admin_vhost", return_value=path),
                  patch.object(m, "main_config", return_value=main),
                  patch.object(m.pwd, "getpwnam", return_value=account),
                  patch.object(m.pwd, "getpwall", return_value=[account]),
                  patch.object(m.grp, "getgrnam", return_value=group),
                  patch.object(m.os, "getgrouplist", side_effect=lambda _, gid: [gid])):
            p.start()
            self.addCleanup(p.stop)
        return receipt_path, receipt, path, main, gateway, secret, private

    def test_php_gateway_adopts_verified_r2_without_ols_throttle(self):
        self.php_gateway_fixture()
        m.wizard_gate(self.w.s)

    def test_php_gateway_rejects_unverified_or_incomplete_receipt(self):
        receipt_path, receipt, *_ = self.php_gateway_fixture()
        for changed in ({"phase": "restored"}, {"checks": 80}, {"contract": "other"},
                        {"normalized_observations": []}, {"gateway_sha256": "0" * 64},
                        {"credential": "/unexpected"}, {"port": 3793}):
            with self.subTest(changed=changed):
                atomic(receipt_path, json.dumps({**receipt, **changed}))
                with self.assertRaises(Stop):
                    m.wizard_gate(self.w.s)

    def test_php_gateway_rejects_changed_files_and_permission(self):
        _, _, path, main, gateway, secret, private = self.php_gateway_fixture()
        for target in (path, main, gateway, secret):
            original = target.read_bytes()
            with self.subTest(target=target.name):
                target.write_bytes(original + b"\nmodified")
                with self.assertRaises(Stop):
                    m.wizard_gate(self.w.s)
                target.write_bytes(original)
        for target, mode in ((private, 0o755), (secret, 0o644), (gateway, 0o666)):
            original = target.stat().st_mode & 0o777
            target.chmod(mode)
            with self.assertRaises(Stop):
                m.wizard_gate(self.w.s)
            target.chmod(original)
        m.wizard_gate(self.w.s)

    def test_php_gateway_rejects_current_key_in_ols_history(self):
        _, _, path, *_ = self.php_gateway_fixture()
        atomic(path.with_name("vhost.conf0,v"), KEY)
        with self.assertRaises(Stop):
            m.wizard_gate(self.w.s)

    def test_php_gateway_rejects_ambiguous_group_and_missing_draft(self):
        self.php_gateway_fixture()
        with patch.object(m.grp, "getgrnam", return_value=SimpleNamespace(
                gr_gid=10501, gr_mem=["other-user"])), self.assertRaises(Stop):
            m.wizard_gate(self.w.s)
        self.w.path.unlink()
        with self.assertRaises(Stop):
            m.wizard_gate(self.w.s)

    def r3_fixture(self):
        receipt_path, receipt, path, main, gateway, secret, private = self.php_gateway_fixture()
        target = self.root / "approved-release"
        artifacts = target / "deploy/php-gateway"
        artifacts.mkdir(parents=True)
        r2 = gateway.read_text()
        r3 = "<?php // isolated R3 fixture\n"
        atomic(artifacts / "r2.php", r2, 0o644)
        atomic(artifacts / "r3.php", r3, 0o644)
        atomic(target / "dist/src/console/passkeys.js", "// fixture\n", 0o640)
        old = self.root / "old-release"
        old.mkdir()
        service = self.w.s
        service.state = {"published": "a" * 40, "prepared": m.BRIDGE_RELEASE, "phase": "published"}
        for name, value in (("BRIDGE_SITE", service.site), ("BRIDGE_DOMAIN", DOMAIN),
                            ("PHP_GATEWAY_R3_SHA256", m.digest(artifacts / "r3.php"))):
            p = patch.object(m, name, value)
            p.start()
            self.addCleanup(p.stop)
        for p in (patch.object(m, "bridge_scope"), patch.object(m, "require_bridge_maintenance", return_value=m.BRIDGE_RELEASE),
                  patch.object(service, "verify", side_effect=lambda sha: target if sha == m.BRIDGE_RELEASE else old)):
            p.start()
            self.addCleanup(p.stop)
        rows = [{"case": name, "pass": True, "status": 403, "upstream": False, "outcome": "edge-rejected"}
                for name in sorted(m.r3_normalized_names())]
        verified = {"schema": 1, "kind": "php-gateway-r3", "phase": "verified", "domain": DOMAIN,
                    "port": 3792, "contract": "normalized-header-v3", "gateway_sha256": m.PHP_GATEWAY_R3_SHA256,
                    "r2_receipt_sha256": m.digest(receipt_path), "legacy_checks": 81,
                    "checks": 81 + len(m.r3_case_names()), "passkey_cases": sorted(m.r3_case_names()),
                    "normalized_observations": rows}
        return gateway, r2, r3, receipt_path, secret, verified

    def test_r3_receipt_requires_original_receipt_and_complete_runtime_cases(self):
        gateway, r2, r3, original, secret, receipt = self.r3_fixture()
        original_bytes, key_bytes = original.read_bytes(), secret.read_bytes()
        self.assertEqual(m.php_gateway_gate(self.w.s), 2)
        atomic(gateway, r3, 0o644)
        with self.assertRaises(Stop):
            m.php_gateway_gate(self.w.s)
        sidecar = m.php_gateway_r3_receipt(self.w.site)
        self.assertEqual(len(m.r3_case_names()), 59)
        self.assertEqual(len(set(m.r3_case_names())), 59)
        self.assertEqual(len(m.r3_normalized_names()), 22)
        atomic(sidecar, json.dumps(receipt))
        self.assertEqual(m.php_gateway_gate(self.w.s), 3)
        for changed in ({"phase":"switching"}, {"checks":139}, {"legacy_checks":80},
                        {"passkey_cases":receipt["passkey_cases"][:-1]},
                        {"r2_receipt_sha256":"0"*64}, {"gateway_sha256":"0"*64},
                        {"normalized_observations":receipt["normalized_observations"][:-1]}):
            with self.subTest(changed=list(changed)), self.assertRaises(Stop):
                atomic(sidecar, json.dumps({**receipt, **changed}))
                m.php_gateway_gate(self.w.s)
        rows = [dict(row) for row in receipt["normalized_observations"]]
        invalid = next(row for row in rows if row["case"].endswith("duplicate identical invalid"))
        invalid.update(status=200, upstream=True, outcome="normalized-valid")
        atomic(sidecar, json.dumps({**receipt, "normalized_observations":rows}))
        with self.assertRaises(Stop):
            m.php_gateway_gate(self.w.s)
        atomic(sidecar, json.dumps(receipt))
        atomic(gateway, r2, 0o644)
        with self.assertRaises(Stop):
            m.php_gateway_gate(self.w.s)
        atomic(gateway, r3, 0o644)
        self.assertEqual(original.read_bytes(), original_bytes)
        self.assertEqual(secret.read_bytes(), key_bytes)
        self.assertEqual(m.php_gateway_gate(self.w.s), 3)

    def test_passkey_mode_requires_verified_r3_and_compatible_release(self):
        gateway, r2, r3, _, _, receipt = self.r3_fixture()
        original_env = self.w.env_path.read_bytes()
        with self.assertRaises(Stop):
            m.set_passkey_mode(self.w.s, "1")
        self.assertEqual(self.w.env_path.read_bytes(), original_env)
        atomic(self.w.env_path, original_env.decode() + "CR_PASSKEYS_ENABLED=1\n")
        with self.assertRaises(Stop):
            m.wizard_gate(self.w.s)
        m.set_passkey_mode(self.w.s, "0")
        atomic(gateway, r3, 0o644)
        atomic(m.php_gateway_r3_receipt(self.w.site), json.dumps(receipt))
        m.set_passkey_mode(self.w.s, "1")
        self.assertTrue(m.passkey_flag(self.w.s))
        m.require_passkey_release(self.w.s, m.BRIDGE_RELEASE)
        with self.assertRaises(Stop):
            m.require_passkey_release(self.w.s, "a"*40)
        m.set_passkey_mode(self.w.s, "0")
        self.assertFalse(m.passkey_flag(self.w.s))
        m.require_passkey_release(self.w.s, "a"*40)
        self.assertEqual(self.w.env_path.read_text(), original_env.decode() + "CR_PASSKEYS_ENABLED=0\n")
        with self.assertRaises(Stop):
            m.set_passkey_mode(self.w.s, "true")

    def test_r3_migration_only_records_receipt_after_matrix_and_retains_r2_on_restore(self):
        gateway, r2, r3, original, secret, receipt = self.r3_fixture()
        before = (original.read_bytes(), secret.read_bytes(), self.w.env_path.read_bytes())
        sidecar = m.php_gateway_r3_receipt(self.w.site)
        def qualify(service):
            self.assertEqual(gateway.read_text(), r3)
            self.assertFalse(sidecar.exists())
            return receipt["checks"], receipt["normalized_observations"]
        with patch.object(m, "legacy_gateway_health", return_value={"fixture":"200"}), \
                patch.object(m, "qualify_gateway_r3", side_effect=qualify):
            m.migrate_gateway_r3(self.w.s, m.BRIDGE_RELEASE)
        self.assertEqual(m.php_gateway_gate(self.w.s), 3)
        self.assertEqual((original.read_bytes(), secret.read_bytes(), self.w.env_path.read_bytes()), before)
        m.restore_gateway_r2(self.w.s, m.BRIDGE_RELEASE)
        self.assertEqual(gateway.read_text(), r2)
        self.assertFalse(sidecar.exists())
        self.assertEqual(len(list(self.config.glob(sidecar.name + ".retired-*"))), 1)
        self.assertEqual(m.php_gateway_gate(self.w.s), 2)
        self.assertEqual((original.read_bytes(), secret.read_bytes(), self.w.env_path.read_bytes()), before)

    def test_r3_migration_failure_and_interrupted_replacement_do_not_accept_receipt(self):
        gateway, r2, r3, _, _, receipt = self.r3_fixture()
        sidecar = m.php_gateway_r3_receipt(self.w.site)
        with patch.object(m, "legacy_gateway_health", return_value={"fixture":"200"}), \
                patch.object(m, "qualify_gateway_r3", side_effect=Stop("fixture matrix failure")), \
                self.assertRaisesRegex(Stop, "fixture matrix failure"):
            m.migrate_gateway_r3(self.w.s, m.BRIDGE_RELEASE)
        self.assertEqual(gateway.read_text(), r2)
        self.assertFalse(sidecar.exists())
        with patch.object(m, "legacy_gateway_health", return_value={"fixture":"200"}), \
                patch.object(m, "qualify_gateway_r3", return_value=(139, receipt["normalized_observations"])), \
                self.assertRaises(Stop):
            m.migrate_gateway_r3(self.w.s, m.BRIDGE_RELEASE)
        self.assertEqual(gateway.read_text(), r2)
        self.assertFalse(sidecar.exists())
        atomic(gateway, r3, 0o644)
        with self.assertRaises(Stop):
            m.php_gateway_gate(self.w.s)
        m.restore_gateway_r2(self.w.s, m.BRIDGE_RELEASE)
        self.assertEqual(gateway.read_text(), r2)
        atomic(gateway, "<?php // foreign change\n", 0o644)
        with self.assertRaises(Stop):
            m.restore_gateway_r2(self.w.s, m.BRIDGE_RELEASE)
        self.assertIn("foreign change", gateway.read_text())

    def test_gateway_maintenance_refuses_running_or_unsettled_service(self):
        service = SimpleNamespace(site=m.BRIDGE_SITE,
                                  c={"domain":m.BRIDGE_DOMAIN,"port":3792,
                                     "repository":"git@github.com:crinfinity/cr-notification-bridge.git",
                                     "branch":"feature/p01-discord-core"},
                                  unit="fixture.service", state={"phase":"published","published":"a"*40},
                                  installed_unit=lambda:None, current_commit=lambda:"a"*40, listeners=lambda:"")
        with patch.object(m, "run", side_effect=["inactive","disabled"]):
            self.assertEqual(m.require_bridge_maintenance(service), "a"*40)
        for values in (["active","disabled"], ["inactive","enabled"]):
            with patch.object(m, "run", side_effect=values), self.assertRaises(Stop):
                m.require_bridge_maintenance(service)
        service.listeners = lambda:"busy"
        with patch.object(m, "run", side_effect=["inactive","disabled"]), self.assertRaises(Stop):
            m.require_bridge_maintenance(service)
        service.state["phase"] = "switching"
        with self.assertRaises(Stop):
            m.require_bridge_maintenance(service)
        service.site = "foreign"
        with self.assertRaises(Stop):
            m.bridge_scope(service)

    def test_php_gateway_receipt_blocks_old_proxy_wizard(self):
        self.php_gateway_fixture()
        with self.assertRaises(Stop):
            self.w.proxy(self.w.s.c)

    def test_proxy_rollback_restores_both_files_and_rotates_key(self):
        path, main, receipt = self.ready_fixture()
        receipt.update(phase="switching", original=hashlib.sha256(VHOST.encode()).hexdigest(),
                       main_original=hashlib.sha256(MAIN.encode()).hexdigest(),
                       main_candidate=m.digest(main), mode=0o640, uid=0, gid=0,
                       main_mode=0o640, main_uid=0, main_gid=0)
        atomic(self.w.proxy_backup, VHOST)
        atomic(self.w.main_backup, MAIN)
        with patch.object(m, "admin_vhost", return_value=path), patch.object(m, "main_config", return_value=main), \
                patch.object(m, "run") as command, \
                patch.object(m.subprocess, "run", return_value=SimpleNamespace(
                    returncode=1, stdout="", stderr=OLS_WARNINGS)) as validation:
            self.w.proxy_restore(receipt)
        validation.assert_called_once()
        self.assertEqual(path.read_text(), VHOST)
        self.assertEqual(main.read_text(), MAIN)
        self.assertNotEqual((self.w.creds / "proxy-key").read_text().strip(), KEY)
        self.assertEqual(json.loads(self.w.proxy_receipt.read_text())["phase"], "restored")
        command.assert_called_once_with([m.OLS / "bin/lswsctrl", "restart"], capture=True)

    def test_ols_baseline_and_candidate_diagnostics_remain_strict_and_private(self):
        with patch.object(m.subprocess, "run", return_value=SimpleNamespace(
                returncode=1, stdout=OLS_WARNINGS, stderr="")):
            baseline = self.w.validate_ols("baseline")
            self.assertEqual(self.w.validate_ols("candidate", baseline), baseline)
            with self.assertRaises(Stop):
                self.w.validate_ols("candidate", [])
        with patch.object(m.subprocess, "run", return_value=SimpleNamespace(
                returncode=0, stdout=OLS_WARNINGS, stderr="[ERROR] invalid " + KEY)):
            with self.assertRaises(Stop) as raised:
                self.w.validate_ols("candidate", baseline)
        self.assertIn("exit 0", str(raised.exception))
        self.assertNotIn(KEY, str(raised.exception))
        log = self.config / ".ols-fixture-candidate.log"
        self.assertEqual(log.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(KEY, log.read_text())
        self.assertIn("[REDACTED]", log.read_text())

    def test_proxy_rollback_refuses_concurrent_main_change(self):
        path, main, receipt = self.ready_fixture()
        original_path = path.read_bytes()
        receipt.update(original=hashlib.sha256(VHOST.encode()).hexdigest(),
                       main_original=hashlib.sha256(MAIN.encode()).hexdigest(),
                       main_candidate=m.digest(main))
        atomic(self.w.proxy_backup, VHOST)
        atomic(self.w.main_backup, MAIN)
        atomic(main, main.read_text() + "\n# concurrent change\n")
        with patch.object(m, "admin_vhost", return_value=path), patch.object(m, "main_config", return_value=main), \
                patch.object(m, "run") as command, self.assertRaises(Stop):
            self.w.proxy_restore(receipt)
        self.assertEqual(path.read_bytes(), original_path)
        command.assert_not_called()

    def test_proxy_key_copies_must_be_private(self):
        path, _, _ = self.ready_fixture()
        copy = path.parent / "vhost.conf.txt"
        atomic(copy, KEY, 0o640)
        with self.assertRaises(Stop):
            m.private_proxy_copies(path, KEY)
        os.chmod(copy, 0o600)
        m.private_proxy_copies(path, KEY)

    def test_unpublished_failed_unit_can_resume_setup(self):
        self.w.s.unit_path.touch()
        self.w.s.state_path = self.root / "state.json"
        self.w.s.current = self.root / "current"
        atomic(self.w.s.state_path, json.dumps({"phase": "publish_failed", "published": None}))
        with patch.object(self.w.s, "initialize"), patch.object(self.w.s, "installed_unit"), \
                patch.object(self.w.s, "listeners", return_value=""), \
                patch.object(m, "run", side_effect=["inactive", "disabled"]):
            self.assertTrue(self.w.editable(profile()))
        atomic(self.w.s.state_path, json.dumps({"phase": "switching", "published": None}))
        self.assertFalse(self.w.editable(profile()))

    def test_explicit_credential_correction_before_publish(self):
        self.w.creds.mkdir(mode=0o700)
        atomic(self.w.env_path, "APP_ORIGIN=https://" + DOMAIN + "\n")
        atomic(self.w.creds / "console-code", "old\n")
        atomic(self.w.creds / "proxy-key", KEY + "\n")
        self.w.data["proxy_credential"] = "proxy-key"
        with patch.object(m, "confirm", side_effect=[False, True]), \
                patch.object(m, "choose", return_value="Enter privately"), \
                patch.object(m.getpass, "getpass", return_value="corrected"):
            self.w.configure_inputs(profile())
        self.assertEqual((self.w.creds / "console-code").read_text(), "corrected\n")
        self.assertEqual((self.w.creds / "proxy-key").read_text(), KEY + "\n")


if __name__ == "__main__":
    unittest.main()
