"""Offline failure-path fixtures. No real systemd, network or production writes."""
import io
import json
import os
import pathlib
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lib/cr-web"))
import service as m
from project import Stop

OLD = "a" * 40
NEW = "b" * 40


class FakeService(m.Service):
    def __init__(self, root, previous=OLD):
        self.root = root
        self.current = root / "current"
        self.state_path = root / "state.json"
        self.state = {"published": previous, "prepared": NEW, "phase": "published"}
        self.commit = previous
        self.unit = "fixture.service"
        self.actions = []
        self.fail = set()
        self.c = {"port": 3792}
        self.releases = root / "releases"

    def check_runtime(self):
        pass

    def verify(self, commit):
        if commit not in (OLD, NEW):
            raise Stop("Invalid release")
        return self.root / commit

    def current_commit(self):
        return self.commit

    def installed_unit(self, create=False):
        self.actions.append("unit")

    def listeners(self):
        return ""

    def switch(self, commit):
        self.verify(commit)
        self.commit = commit
        self.actions.append("switch:" + commit)

    def health(self):
        if self.commit in self.fail:
            raise Stop("Fixture health failed")

    def wait_health(self):
        self.health()


class ServiceTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = pathlib.Path(self.temp.name)
        self.commands = []
        self.enabled = True

    def command(self, args, **kwargs):
        self.commands.append(args)
        if args[1:3] == ["show", "fixture.service"]:
            return "enabled" if self.enabled else "disabled"
        if args[1] == "disable":
            self.enabled = False
        if args[1] == "enable":
            self.enabled = True
        return ""

    def test_success_publish_disables_boot_during_switch(self):
        fixture = FakeService(self.root)
        with patch.object(m, "run", self.command):
            fixture.publish(NEW)
        self.assertEqual(fixture.state["published"], NEW)
        self.assertEqual(fixture.state["previous"], OLD)
        self.assertTrue(self.enabled)
        self.assertEqual([a[1] for a in self.commands], ["show", "disable", "stop", "start", "enable"])

    def test_failed_publish_restores_old_release(self):
        fixture = FakeService(self.root)
        fixture.fail = {NEW}
        with patch.object(m, "run", self.command), self.assertRaises(Stop):
            fixture.publish(NEW)
        self.assertEqual(fixture.commit, OLD)
        self.assertEqual(fixture.state["phase"], "publish_failed")
        self.assertEqual(fixture.state["published"], OLD)
        self.assertTrue(self.enabled)

    def test_failed_rollback_leaves_hold_and_stops(self):
        fixture = FakeService(self.root)
        fixture.fail = {NEW, OLD}
        with patch.object(m, "run", self.command), self.assertRaises(Stop):
            fixture.publish(NEW)
        self.assertEqual(fixture.state["phase"], "switching")
        self.assertFalse(self.enabled)
        self.assertEqual(self.commands[-1][1], "stop")

    def test_interrupted_publish_refuses_new_switch(self):
        fixture = FakeService(self.root)
        fixture.state["phase"] = "switching"
        with patch.object(m, "run", self.command), self.assertRaises(Stop):
            fixture.publish(NEW)
        self.assertEqual(self.commands, [])

    def test_archive_rejects_escape_and_descendants_of_symlink(self):
        for names in [
            [("source/../escape", None)],
            [("source/link", "/etc/passwd")],
            [("source/link", "../../etc")],
            [("source/link", "target"), ("source/link/file", None)],
        ]:
            archive = self.root / "bad.tar"
            with tarfile.open(archive, "w") as tar:
                for name, link in names:
                    info = tarfile.TarInfo(name)
                    if link:
                        info.type = tarfile.SYMTYPE
                        info.linkname = link
                        tar.addfile(info)
                    else:
                        info.size = 1
                        tar.addfile(info, io.BytesIO(b"x"))
            with patch.object(m, "run") as command, self.assertRaises(Stop):
                m.extract_verified(archive, self.root, "source")
            command.assert_not_called()

    def test_archive_valid_internal_symlink(self):
        archive = self.root / "good.tar"
        with tarfile.open(archive, "w") as tar:
            info = tarfile.TarInfo("source/app.js")
            info.size = 1
            tar.addfile(info, io.BytesIO(b"x"))
            info = tarfile.TarInfo("source/link")
            info.type = tarfile.SYMTYPE
            info.linkname = "app.js"
            tar.addfile(info)
        m.extract_verified(archive, self.root, "source")
        self.assertEqual((self.root / "source/link").read_text(), "x")

    def test_listener_requires_owned_loopback(self):
        fixture = FakeService(self.root)
        for row in ("LISTEN 0 1 0.0.0.0:3792 0.0.0.0:* users:((node,pid=123,fd=3))",
                    "LISTEN 0 1 127.0.0.1:3792 0.0.0.0:* users:((node,pid=999,fd=3))"):
            with patch.object(m, "run", return_value="123"), patch.object(fixture, "listeners", return_value=row), self.assertRaises(Stop):
                fixture.check_listener()
        with patch.object(m, "run", return_value="123"), patch.object(fixture, "listeners", return_value="LISTEN 0 1 127.0.0.1:3792 0.0.0.0:* users:((node,pid=123,fd=3))"):
            fixture.check_listener()

    @unittest.skipUnless(os.geteuid() == 0, "root-owned temporary configuration fixture")
    def test_registry_refuses_duplicate_port_and_preserves_profile(self):
        cfg = self.root / "services.d"
        path = self.root / "settings.json"
        data = dict(schema=1, kind="node-service", domain="app.example.com",
                    build_user="app-build", service_user="app-run",
                    repository="git@github.com:example/app.git", branch="main",
                    node_version="v24.24.0", packages=["."], build_script="build",
                    entry="dist/main.js", args=[], port=3792, health_path="/healthz",
                    https_health=True, credentials=[])
        path.write_text(json.dumps(data))
        with patch.object(m, "CONFIG", cfg), patch.object(m.Service, "accounts"):
            first = m.Service("first")
            first.configure(path)
            original = first.cfg.read_bytes()
            data.update(domain="other.example.com", build_user="other-build", service_user="other-run")
            path.write_text(json.dumps(data))
            with self.assertRaises(Stop):
                m.Service("second").configure(path)
            self.assertEqual(first.cfg.read_bytes(), original)
            self.assertFalse((cfg / "second.json").exists())

    @unittest.skipUnless(os.geteuid() == 0, "root-owned temporary release fixture")
    def test_artifact_manifest_detects_content_and_escaping_link(self):
        target = self.root / "release"
        target.mkdir()
        file = target / "app.js"
        file.write_text("before")
        before = m.artifact_manifest(target)
        file.write_text("after")
        self.assertNotEqual(before, m.artifact_manifest(target))
        (target / "escape").symlink_to(self.root)
        with self.assertRaises(Stop):
            m.artifact_manifest(target)

    def test_recover_cleans_owned_interrupted_switch(self):
        fixture = FakeService(self.root)
        fixture.releases.mkdir()
        (fixture.releases / NEW).mkdir()
        pending = self.root / ".current-next"
        pending.symlink_to(fixture.releases / NEW)
        fixture.state.update(phase="switching", previous=OLD, previous_enabled=True)
        with patch.object(m, "run", self.command):
            fixture.recover()
        self.assertFalse(pending.is_symlink())
        self.assertEqual(fixture.commit, OLD)
        self.assertTrue(self.enabled)


if __name__ == "__main__":
    unittest.main()
