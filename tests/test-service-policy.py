import copy
import pathlib
import sys
import unittest

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib/cr-web"))
from project import Stop
from service_policy import settings, unit_text, runtime_package, archive_member


class PolicyTest(unittest.TestCase):
    def setUp(self):
        self.c = dict(schema=1, kind="node-service", domain="app.example.com",
                      build_user="app-build", service_user="app-run",
                      repository="git@github.com:example/app.git", branch="feature/test",
                      node_version="v24.24.0", packages=[".", "console"],
                      build_script="console:qualify", entry="dist/src/main.js",
                      args=["--service", "--gateway"], port=3792, health_path="/healthz",
                      https_health=True, credentials=["console-code", "api-token"])

    def test_valid(self):
        self.assertEqual(settings(self.c), self.c)

    def test_reject_unknown_and_injection(self):
        for patch in (dict(hook="id"), dict(build_user="root"), dict(service_user="app-build"),
                      dict(branch="--upload-pack"), dict(repository="ext::id"),
                      dict(entry="../escape.js"), dict(build_script="build;id"),
                      dict(args=["--service\nUser=root"]), dict(port=True), dict(port=80),
                      dict(health_path="//evil.test/?x"), dict(credentials=["../token"]),
                      dict(packages=[".", "../escape"]), dict(packages=[".", "."]),
                      dict(node_version="latest"), dict(kind="wordpress-theme")):
            with self.subTest(patch=patch):
                value = copy.deepcopy(self.c)
                value.update(patch)
                with self.assertRaises(Stop):
                    settings(value)

    def test_unit_uses_private_paths_and_nonroot(self):
        unit = unit_text("app", settings(self.c), pathlib.Path("/opt/cr-web-services/app"),
                         pathlib.Path("/opt/cr-runtime/node-v24.24.0-linux-arm64"),
                         pathlib.Path("/etc/cr-web/services.d"))
        self.assertIn("User=app-run\n", unit)
        self.assertIn("ExecStart=/opt/cr-runtime/node-v24.24.0-linux-arm64/bin/node /opt/cr-web-services/app/current/dist/src/main.js --service --gateway", unit)
        self.assertIn("LoadCredential=api-token:/etc/cr-web/services.d/app.credentials/api-token", unit)
        self.assertIn("ProtectSystem=strict", unit)
        self.assertIn("StateDirectory=cr-web-apps/app", unit)
        with self.assertRaises(Stop):
            unit_text("../bad", self.c, pathlib.Path("/opt/a"), pathlib.Path("/opt/b"), pathlib.Path("/etc/c"))

    def test_runtime_arch(self):
        self.assertEqual(runtime_package("v24.24.0", "aarch64"), "node-v24.24.0-linux-arm64")
        self.assertEqual(runtime_package("v22.23.4", "x86_64"), "node-v22.23.4-linux-x64")
        with self.assertRaises(Stop):
            runtime_package("v24.24.0", "armv7l")

    def test_archive_paths(self):
        self.assertEqual(str(archive_member("source/dist/main.js", "source")), "source/dist/main.js")
        for name in ("/source/file", "source/../etc/passwd", "another/file", ""):
            with self.subTest(name=name), self.assertRaises(Stop):
                archive_member(name, "source")


if __name__ == "__main__":
    unittest.main()
