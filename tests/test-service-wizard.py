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
from service_policy import domain_name, environment_line, vhost_mapping, vhost_throttle, proxy_config, top_blocks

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

    def test_proxy_rollback_restores_both_files_and_rotates_key(self):
        path, main, receipt = self.ready_fixture()
        receipt.update(phase="switching", original=hashlib.sha256(VHOST.encode()).hexdigest(),
                       main_original=hashlib.sha256(MAIN.encode()).hexdigest(),
                       main_candidate=m.digest(main), mode=0o640, uid=0, gid=0,
                       main_mode=0o640, main_uid=0, main_gid=0)
        atomic(self.w.proxy_backup, VHOST)
        atomic(self.w.main_backup, MAIN)
        with patch.object(m, "admin_vhost", return_value=path), patch.object(m, "main_config", return_value=main), \
                patch.object(m, "run") as command:
            self.w.proxy_restore(receipt)
        self.assertEqual(path.read_text(), VHOST)
        self.assertEqual(main.read_text(), MAIN)
        self.assertNotEqual((self.w.creds / "proxy-key").read_text().strip(), KEY)
        self.assertEqual(json.loads(self.w.proxy_receipt.read_text())["phase"], "restored")
        self.assertEqual(command.call_count, 2)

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
