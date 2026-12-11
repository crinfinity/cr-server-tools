#!/usr/bin/env python3
"""Opt-in Node service adapter. No WordPress state or global runtime changes."""
import argparse
import fcntl
import hashlib
import json
import os
import pathlib
import platform
import posixpath
import pwd
import shlex
import stat
import subprocess
import sys
import tarfile
import tempfile
import time

from project import Stop, atomic, load
from service_policy import ID, SHA, DIGEST, match, settings, unit_text, runtime_package, archive_member

P = pathlib.Path
CONFIG = P("/etc/cr-web/services.d")
ROOT = P("/opt/cr-web-services")
RUNTIMES = P("/opt/cr-runtime")
UNITS = P("/etc/systemd/system")


def run(args, timeout=120, capture=False, cwd="/"):
    proc = subprocess.run(list(map(str, args)), cwd=cwd, timeout=timeout,
                          stdout=subprocess.PIPE if capture else None,
                          stderr=subprocess.PIPE if capture else None,
                          text=True, check=False)
    if proc.returncode:
        raise Stop("Command failed: " + P(str(args[0])).name)
    return proc.stdout.strip() if capture else ""


def trusted(path, directory=False, private=False):
    path = P(path)
    if path.resolve() != path:
        raise Stop("Symlinked administrative path")
    info = path.lstat()
    if info.st_uid != 0 or info.st_mode & (0o077 if private else 0o022):
        raise Stop("Unsafe administrative ownership or mode")
    if not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode)):
        raise Stop("Unexpected administrative file type")
    return path


def directory(path, mode=0o755):
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    return trusted(path, directory=True, private=mode == 0o700)


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def extract_verified(archive, destination, prefix):
    """Inspect complete archive before root extraction; no hardlinks or special files."""
    with tarfile.open(archive, "r:*") as tar:
        members = tar.getmembers()
        paths = set()
        links = set()
        for member in members:
            path = archive_member(member.name, prefix)
            if path in paths:
                raise Stop("Duplicate archive path")
            paths.add(path)
            if member.issym():
                links.add(path)
                if member.linkname.startswith("/"):
                    raise Stop("Absolute archive symlink")
                normalized = posixpath.normpath("/" + str(path.parent) + "/" + member.linkname)
                if not normalized.startswith("/" + prefix + "/"):
                    raise Stop("Unsafe archive symlink")
            elif not (member.isdir() or member.isfile()):
                raise Stop("Unsupported archive member")
        if any(parent in links for p in paths for parent in p.parents):
            raise Stop("Archive descends through a symlink")
        if len(members) > 200000 or sum(m.size for m in members) > 2_000_000_000:
            raise Stop("Expanded archive too large")
    run(["tar", "--extract", "--file", archive, "--directory", destination,
         "--no-same-owner", "--no-same-permissions"])


def runtime_install(version, expected):
    if not match(DIGEST, expected):
        raise Stop("Explicit trusted SHA-256 required")
    package = runtime_package(version, platform.machine())
    directory(RUNTIMES)
    target = RUNTIMES / package
    if target.exists() or target.is_symlink():
        raise Stop("Runtime already exists; never overwritten")
    with tempfile.TemporaryDirectory(prefix=".node-", dir=RUNTIMES) as tmp:
        archive = P(tmp) / "node.tar.xz"
        run(["curl", "--fail", "--silent", "--show-error", "--proto", "=https",
             "--max-time", "180", "--max-filesize", "150000000",
             "https://nodejs.org/dist/" + version + "/" + package + ".tar.xz",
             "-o", archive], timeout=200)
        if digest(archive) != expected:
            raise Stop("Runtime SHA-256 mismatch")
        extract_verified(archive, tmp, package)
        extracted = P(tmp) / package
        for current, dirs, files in os.walk(extracted, followlinks=False):
            for name in dirs + files:
                path = P(current) / name
                if not path.is_symlink():
                    os.chmod(path, path.stat().st_mode & 0o755)
        os.chmod(extracted, 0o755)
        artifact_manifest(extracted)
        trusted(extracted / "bin/node")
        os.replace(extracted, target)
    print("[PASS] Isolated runtime installed:", target)


def artifact_manifest(root):
    result = {}
    for current, dirs, files in os.walk(root, followlinks=False):
        for name in sorted(dirs + files):
            path = P(current) / name
            rel = path.relative_to(root).as_posix()
            info = path.lstat()
            if info.st_uid != 0 or (not path.is_symlink() and info.st_mode & 0o022):
                raise Stop("Mutable release artifact")
            if path.is_symlink():
                if not path.resolve(strict=True).is_relative_to(root):
                    raise Stop("Release contains escaping symlink")
                result[rel] = ["link", os.readlink(path)]
            elif stat.S_ISREG(info.st_mode):
                result[rel] = ["file", digest(path), stat.S_IMODE(info.st_mode)]
            elif stat.S_ISDIR(info.st_mode):
                result[rel] = ["dir", stat.S_IMODE(info.st_mode)]
            else:
                raise Stop("Unsupported release artifact")
    return result


class Service:
    def __init__(self, site):
        if not match(ID, site):
            raise Stop("Invalid service ID")
        self.site = site
        self.cfg = CONFIG / (site + ".json")
        self.root = ROOT / site
        self.unit = "cr-web-node-" + site + ".service"
        self.unit_path = UNITS / self.unit
        self.state_path = self.root / "state.json"
        self.current = self.root / "current"

    def configure(self, source):
        directory(CONFIG, 0o700)
        c = settings(load(source))
        self.accounts(c)
        with (CONFIG / ".configure.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            if self.cfg.exists() or self.cfg.is_symlink():
                raise Stop("Existing service settings are immutable; no automatic adoption")
            for path in CONFIG.glob("*.json"):
                existing = settings(load(trusted(path, private=True)))
                if existing["port"] == c["port"] or existing["domain"] == c["domain"] or set(
                        [existing["build_user"], existing["service_user"]]) & set([c["build_user"], c["service_user"]]):
                    raise Stop("Service port, domain or dedicated accounts already registered")
            atomic(self.cfg, json.dumps(c, indent=2) + "\n")
        print("[PASS] Service configured; no service installed")

    @staticmethod
    def accounts(c):
        build = pwd.getpwnam(c["build_user"])
        service = pwd.getpwnam(c["service_user"])
        if build.pw_uid == 0 or service.pw_uid == 0 or build.pw_uid == service.pw_uid or build.pw_gid == service.pw_gid or service.pw_gid == 0:
            raise Stop("Separate non-root accounts required")
        return build, service

    def initialize(self):
        trusted(CONFIG, directory=True, private=True)
        self.c = settings(load(trusted(self.cfg, private=True)))
        self.build, self.service = self.accounts(self.c)
        directory(ROOT)
        directory(self.root)
        self.runtime = RUNTIMES / runtime_package(self.c["node_version"], platform.machine())
        self.releases = directory(self.root / "releases")
        self.receipts = directory(self.root / "receipts", 0o700)
        self.state = {}

    def save(self, **data):
        self.state.update(data)
        atomic(self.state_path, json.dumps(self.state, indent=2) + "\n")

    def app_command(self, args, env=None):
        # No repository commands or package scripts run as root.
        values = {"PATH": str(self.runtime / "bin") + ":/usr/bin:/bin",
                  "HOME": self.build.pw_dir, "GIT_CONFIG_NOSYSTEM": "1",
                  "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_TERMINAL_PROMPT": "0"}
        values.update(env or {})
        return ["sudo", "-H", "-u", self.c["build_user"], "--", "env", "-i",
                *[k + "=" + v for k, v in values.items()], *args]

    def app(self, args, cwd, env=None, capture=False):
        return run(self.app_command(args, env), cwd=cwd, timeout=1800, capture=capture)

    def check_runtime(self):
        trusted(RUNTIMES, directory=True)
        trusted(self.runtime, directory=True)
        trusted(self.runtime / "bin", directory=True)
        trusted(self.runtime / "bin/node")
        version = self.app([self.runtime / "bin/node", "--version"], "/",
                           capture=True)
        if version != self.c["node_version"]:
            raise Stop("Runtime version mismatch")

    def prepare(self, commit):
        if not match(SHA, commit):
            raise Stop("Explicit accepted commit SHA required")
        self.check_runtime()
        target = self.releases / commit
        receipt = self.receipts / (commit + ".json")
        if target.exists() or target.is_symlink() or receipt.exists() or receipt.is_symlink():
            self.verify(commit)
            self.save(prepared=commit)
            return
        key = P(self.build.pw_dir) / ".ssh" / (self.site + "_deploy")
        info = key.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != self.build.pw_uid or info.st_mode & 0o077:
            raise Stop("Unsafe deploy key")
        ssh = shlex.join(["ssh", "-i", str(key), "-o", "IdentitiesOnly=yes",
                          "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes"])
        env = {"GIT_SSH_COMMAND": ssh}
        # Root owns the parent; only the disposable build directory is user-writable.
        with tempfile.TemporaryDirectory(prefix=".build-", dir=self.root) as tmp:
            staging = P(tmp)
            os.chmod(staging, 0o711)
            work = staging / "work"
            work.mkdir()
            os.chown(work, self.build.pw_uid, self.build.pw_gid)
            source = work / "source"
            self.app(["git", "clone", "--no-tags", "--single-branch", "--branch",
                      self.c["branch"], "--", self.c["repository"], source], work, env)
            actual = self.app(["git", "rev-parse", "HEAD"], source, env, True)
            if actual != commit:
                raise Stop("Branch tip differs from approved commit")
            for package in self.c["packages"]:
                folder = source / package
                if not folder.resolve().is_relative_to(source) or not all(
                        (folder / name).is_file() for name in ("package.json", "package-lock.json")):
                    raise Stop("Missing locked package")
                self.app(["npm", "ci", "--ignore-scripts"], folder)
                self.app(["npm", "audit", "--audit-level=low"], folder)
            self.app(["npm", "run", self.c["build_script"]], source)
            if self.app(["git", "status", "--porcelain", "--untracked-files=all"], source, env, True):
                raise Stop("Build changed tracked or non-ignored source")
            if not (source / self.c["entry"]).is_file():
                raise Stop("Build entry missing")
            # Archive reads are performed under the build UID, never by root.
            # Root alone writes the archive; validate it before extracting.
            archive = staging / "release.tar"
            with archive.open("xb") as out:
                os.fchmod(out.fileno(), 0o600)
                command = ["timeout", "--kill-after=5s", "1800", *self.app_command([
                    "tar", "--create", "--file", "-", "--hard-dereference",
                    "--exclude=.git", "--exclude=.env", "--exclude=.env.*",
                    "-C", work, "source"])]
                with subprocess.Popen(list(map(str, command)), stdout=subprocess.PIPE, cwd="/") as proc:
                    try:
                        while True:
                            block = proc.stdout.read(1024 * 1024)
                            if not block:
                                break
                            out.write(block)
                            if out.tell() > 2_100_000_000:
                                raise Stop("Build archive too large")
                    except BaseException:
                        proc.kill()
                        raise
                    if proc.wait():
                        raise Stop("Build artifact export failed")
            if archive.stat().st_size > 2_100_000_000:
                raise Stop("Build archive too large")
            isolated = staging / "isolated"
            isolated.mkdir(mode=0o700)
            extract_verified(archive, isolated, "source")
            frozen = isolated / "source"
            for current, dirs, files in os.walk(frozen, followlinks=False):
                for name in dirs + files:
                    p = P(current) / name
                    if not p.is_symlink():
                        mode = p.lstat().st_mode
                        if not (stat.S_ISREG(mode) or stat.S_ISDIR(mode)):
                            raise Stop("Unsafe artifact type")
                        os.chown(p, 0, self.service.pw_gid)
                        os.chmod(p, 0o750 if stat.S_ISDIR(mode) or mode & 0o111 else 0o640)
                    else:
                        os.lchown(p, 0, self.service.pw_gid)
            os.chown(frozen, 0, self.service.pw_gid)
            os.chmod(frozen, 0o750)
            manifest = artifact_manifest(frozen)
            if self.c["entry"] not in manifest or manifest[self.c["entry"]][0] != "file":
                raise Stop("Invalid release entry")
            os.replace(frozen, target)
            atomic(receipt, json.dumps({"commit": commit, "settings": self.c, "runtime_sha256": digest(self.runtime / "bin/node"), "files": manifest}) + "\n")
        self.save(prepared=commit)
        print("[PASS] Prepared immutable release:", commit)

    def verify(self, commit):
        if not match(SHA, commit):
            raise Stop("Invalid release identity")
        target = trusted(self.releases / commit, directory=True)
        receipt = load(trusted(self.receipts / (commit + ".json"), private=True))
        if receipt != {"commit": commit, "settings": self.c, "runtime_sha256": digest(self.runtime / "bin/node"), "files": artifact_manifest(target)}:
            raise Stop("Release receipt mismatch")
        return target

    def installed_unit(self, create=False):
        trusted(CONFIG / (self.site + ".env"), private=True)
        for name in self.c["credentials"]:
            trusted(CONFIG / (self.site + ".credentials") / name, private=True)
        wanted = unit_text(self.site, self.c, self.root, self.runtime, CONFIG)
        if self.unit_path.exists() or self.unit_path.is_symlink():
            if trusted(self.unit_path).read_text() != wanted:
                raise Stop("Foreign or modified systemd unit")
        elif create:
            # Refuse existing service of the same name under another unit search path.
            state = run(["systemctl", "show", self.unit, "-p", "LoadState", "--value"], capture=True)
            if state != "not-found":
                raise Stop("Existing unmanaged unit")
            atomic(self.unit_path, wanted, 0o644)
            run(["systemctl", "daemon-reload"])
        else:
            raise Stop("Service unit not installed")
        fragment = run(["systemctl", "show", self.unit, "-p", "FragmentPath", "--value"], capture=True)
        dropins = run(["systemctl", "show", self.unit, "-p", "DropInPaths", "--value"], capture=True)
        if fragment != str(self.unit_path) or dropins:
            raise Stop("Unexpected effective systemd unit or override")

    def switch(self, commit):
        target = self.verify(commit)
        tmp = self.root / ".current-next"
        if tmp.exists() or tmp.is_symlink():
            raise Stop("Interrupted switch; inspect private state")
        tmp.symlink_to(target)
        os.replace(tmp, self.current)

    def current_commit(self):
        if not self.current.exists() and not self.current.is_symlink():
            return None
        if not self.current.is_symlink():
            raise Stop("Current release is not a managed symlink")
        target = self.current.resolve(strict=True)
        if target.parent != self.releases:
            raise Stop("Foreign current release")
        self.verify(target.name)
        return target.name

    def listeners(self):
        return run(["ss", "-H", "-ltnp", "sport = :" + str(self.c["port"])], capture=True)

    def check_listener(self):
        pid = run(["systemctl", "show", self.unit, "-p", "MainPID", "--value"], capture=True)
        rows = self.listeners().splitlines()
        if not pid.isdigit() or pid == "0" or len(rows) != 1:
            raise Stop("Expected a single service listener")
        row = rows[0]
        if len(row.split()) < 5 or row.split()[3] != "127.0.0.1:" + str(self.c["port"]) or "pid=" + pid + "," not in row:
            raise Stop("Listener is not the expected loopback service")

    def health(self):
        run(["systemctl", "is-active", "--quiet", self.unit])
        self.check_listener()
        url = "http://127.0.0.1:" + str(self.c["port"]) + self.c["health_path"]
        base = ["curl", "--noproxy", "*", "--silent", "--show-error", "--max-time", "5",
                "--max-filesize", "65536", "--write-out", "\\n%{http_code}"]
        def probe(command):
            body, _, code = run(command, capture=True).rpartition("\n")
            if code != "200" or not body.strip():
                raise Stop("Health endpoint failed")
            return body.strip()
        internal = probe(base + [url])
        if self.c["https_health"]:
            domain = self.c["domain"]
            public = probe(base + ["--resolve", domain + ":443:127.0.0.1",
                                   "https://" + domain + self.c["health_path"]])
            if public != internal:
                raise Stop("HTTPS origin response differs from internal health")

    def wait_health(self):
        deadline = time.monotonic() + 125
        while time.monotonic() < deadline:
            try:
                self.health()
                return
            except (Stop, subprocess.TimeoutExpired):
                time.sleep(2)
        raise Stop("Service readiness deadline exceeded")

    def publish(self, commit):
        self.check_runtime()
        self.verify(commit)
        previous = self.current_commit()
        if self.state.get("phase") == "switching":
            raise Stop("Interrupted publish; inspect service and receipt before recovery")
        if previous != self.state.get("published"):
            raise Stop("Current release and receipt disagree")
        if previous == commit:
            self.installed_unit()
            self.health()
            print("[PASS] Already published:", commit)
            return
        if not previous and self.listeners():
            raise Stop("Port already in use")
        self.installed_unit(create=True)
        boot_state = run(["systemctl", "show", self.unit, "-p", "UnitFileState", "--value"], capture=True)
        if boot_state not in ("enabled", "disabled"):
            raise Stop("Unexpected unit enable state")
        self.save(phase="switching", previous=previous, candidate=commit, previous_enabled=boot_state == "enabled")
        try:
            # Never let an interrupted publish boot an unaccepted candidate.
            if boot_state == "enabled":
                run(["systemctl", "disable", self.unit])
            if previous:
                run(["systemctl", "stop", self.unit])
            if self.listeners():
                raise Stop("Port remains occupied")
            self.switch(commit)
            run(["systemctl", "start", self.unit])
            self.wait_health()
        except (Stop, OSError, subprocess.TimeoutExpired):
            self.recover()
            raise Stop("Publish failed; prior code restored where available")
        self.save(phase="published", published=commit, previous=previous, candidate=None)
        if boot_state == "enabled":
            run(["systemctl", "enable", self.unit])
        print("[PASS] Published and health checked:", commit)

    def recover(self):
        if self.state.get("phase") != "switching":
            raise Stop("No interrupted publish to recover")
        self.installed_unit()
        previous = self.state.get("previous")
        if run(["systemctl", "show", self.unit, "-p", "UnitFileState", "--value"], capture=True) == "enabled":
            run(["systemctl", "disable", self.unit])
        run(["systemctl", "stop", self.unit])
        if self.listeners():
            raise Stop("Port remains occupied; recovery held")
        pending = self.root / ".current-next"
        if pending.is_symlink():
            target = pending.resolve(strict=True)
            if target.parent != self.releases:
                raise Stop("Foreign pending release")
            self.verify(target.name)
            pending.unlink()
        elif pending.exists():
            raise Stop("Foreign pending release")
        if previous:
            self.switch(previous)
            try:
                run(["systemctl", "start", self.unit])
                self.wait_health()
            except (Stop, OSError, subprocess.TimeoutExpired):
                run(["systemctl", "stop", self.unit])
                raise Stop("Previous release not healthy; service held for recovery")
        elif self.current.is_symlink():
            self.current_commit()
            self.current.unlink()
        self.save(phase="publish_failed", published=previous, candidate=None)
        if previous and self.state.get("previous_enabled"):
            run(["systemctl", "enable", self.unit])

    def execute(self, action, value):
        if action == "configure":
            self.configure(value)
            return
        self.initialize()
        with (self.root / "operation.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Stop("Service operation already active") from exc
            self.state = load(trusted(self.state_path, private=True)) if self.state_path.exists() else {}
            if action == "prepare":
                self.prepare(value)
            elif action == "publish":
                self.publish(self.state.get("prepared"))
            elif action == "rollback":
                self.publish(self.state.get("previous"))
            elif action == "recover":
                self.recover()
            elif action == "status":
                print(json.dumps(self.state, indent=2))
                print("Current:", self.current_commit() or "none")
                if self.unit_path.exists():
                    self.installed_unit()
                    print(run(["systemctl", "show", self.unit, "-p", "ActiveState,SubState,Result"], capture=True))
            elif action == "health":
                self.installed_unit()
                self.health()
                print("[PASS] Service and configured health endpoints")
            elif action in ("start", "stop", "restart", "enable", "disable"):
                self.installed_unit()
                if action not in ("stop", "disable"):
                    current = self.current_commit()
                    if not current or current != self.state.get("published") or self.state.get("phase") == "switching":
                        raise Stop("No accepted current release")
                    if action == "enable":
                        self.health()
                    if action == "start" and self.listeners():
                        self.check_listener()
                run(["systemctl", action, self.unit])
                if action in ("start", "restart"):
                    try:
                        self.wait_health()
                    except (Stop, OSError, subprocess.TimeoutExpired):
                        run(["systemctl", "stop", self.unit])
                        raise
            elif action == "logs":
                self.installed_unit()
                run(["journalctl", "-u", self.unit, "-n", "50", "--no-pager"])
            else:
                raise Stop("Unknown service action")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "runtime-list", "runtime-install", "configure",
                        "prepare", "publish", "rollback", "recover", "status", "health", "start", "stop",
                        "restart", "enable", "disable", "logs"])
    parser.add_argument("target", nargs="?")
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise Stop("Root required")
    if args.action == "list":
        if CONFIG.exists():
            trusted(CONFIG, directory=True, private=True)
            for path in sorted(CONFIG.glob("*.json")):
                if match(ID, path.stem):
                    print(path.stem)
    elif args.action == "runtime-list":
        if RUNTIMES.exists():
            trusted(RUNTIMES, directory=True)
            for path in sorted(RUNTIMES.glob("node-v*-linux-*")):
                print(path.name)
    elif args.action == "runtime-install":
        directory(RUNTIMES)
        with (RUNTIMES / ".install.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise Stop("Runtime installation already active") from exc
            runtime_install(args.target, args.value)
    else:
        Service(args.target).execute(args.action, args.value)


if __name__ == "__main__":
    try:
        main()
    except (Stop, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print("[FAIL]", str(error) if isinstance(error, Stop) else type(error).__name__, file=sys.stderr)
        sys.exit(1)
