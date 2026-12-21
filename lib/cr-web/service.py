#!/usr/bin/env python3
"""Opt-in Node service adapter. No WordPress state or global runtime changes."""
import argparse
import collections
from collections import Counter
import contextlib
import getpass
import grp
import hmac
import re
import secrets
import select
import signal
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
import warnings

from project import Stop, atomic, load
from service_policy import (ID, SHA, DIGEST, VERSION, match, settings, unit_text,
                            runtime_package, archive_member, domain_name, environment_line,
                            vhost_mapping, vhost_throttle, proxy_config, added_cyberpanel_vhosts,
                            SENSITIVE_FILE_DENIAL_BLOCK, sensitive_probe_paths,
                            ols_validation_warnings)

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
                if not match(ID, path.stem):
                    continue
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
        if (CONFIG / (".setup-" + self.site + ".json")).exists():
            known = P(self.build.pw_dir) / ".ssh/known_hosts"
            info = known.lstat()
            if (known.resolve() != known or not stat.S_ISREG(info.st_mode)
                    or info.st_uid != self.build.pw_uid or info.st_mode & 0o077
                    or self.app(["cat", known], "/", capture=True) != GITHUB_HOST):
                raise Stop("Wizard GitHub host key mismatch")
            ssh += " " + shlex.join(["-o", "UserKnownHostsFile=" + str(known),
                                    "-o", "GlobalKnownHostsFile=/dev/null", "-o", "HostKeyAlgorithms=ssh-ed25519"])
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
        require_passkey_release(self, commit)
        if previous:
            require_passkey_release(self, previous)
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
            require_passkey_release(self, previous)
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
            if (action in ("publish", "start", "restart", "enable")
                    or (action in ("prepare", "rollback", "recover") and has_php_gateway(self.site))):
                wizard_gate(self)
            if action == "gateway-r3":
                migrate_gateway_r3(self, value)
            elif action == "gateway-r3-restore":
                restore_gateway_r2(self, value)
            elif action == "passkeys-mode":
                set_passkey_mode(self, value)
            elif action == "prepare":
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
                    require_passkey_release(self, current)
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



# Interactive setup is deliberately separate from the existing release engine.
# Keep this in the existing module so the installed 1.2.0 updater can retrieve it.
OLS = P("/usr/local/lsws")
PHP_GATEWAY_HOME = P("/home")
# Exact PHP ingress artifact exercised by the owner on Oracle in the R2 matrix.
PHP_GATEWAY_R2_SHA256 = "36729279069c53902b411b8bea03a3e047c61008a30712b51b86e2fb4ecc1d18"
PHP_GATEWAY_R3_SHA256 = "f20073cb73a836d6742efee8ad3f698f740279cba64370c149fe045cd4c753af"
BRIDGE_SITE = "cr-notification-bridge"
BRIDGE_DOMAIN = "bot.crinfinity.com"
BRIDGE_RELEASE = "82cba279992d0f4c30357750ff7ad23ef9c83079"
BUILD_HOMES = P("/var/lib/cr-web-build")
GITHUB_HOST = "github.com ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"


def ask(label, default=None):
    value = input(label + (" [" + str(default) + "]" if default is not None else "") + ": ").strip()
    return str(default) if not value and default is not None else value


def confirm(label):
    return ask(label + " (type yes)", "no") == "yes"


def choose(label, options):
    if not options:
        raise Stop("No eligible " + label)
    print("\n" + label)
    for index, value in enumerate(options, 1):
        print(f"  {index}) {value}")
    selected = ask("Choose", "1" if len(options) == 1 else None)
    if not selected.isdecimal() or not 1 <= int(selected) <= len(options):
        raise Stop("Selection cancelled or invalid")
    return options[int(selected) - 1]


def account_name(site, role):
    return "cr-" + site[:14] + "-" + hashlib.sha256(site.encode()).hexdigest()[:8] + "-" + role


def ols_config(path, directory=False):
    if path.resolve() != path:
        raise Stop("Symlinked OpenLiteSpeed configuration")
    info = path.lstat()
    allowed = {0}
    with contextlib.suppress(KeyError):
        allowed.add(pwd.getpwnam("lsadm").pw_uid)
    if (not (stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode))
            or info.st_uid not in allowed or info.st_mode & 0o022):
        raise Stop("Unsafe OpenLiteSpeed configuration ownership")
    return path


def main_config():
    ols_config(OLS / "conf", directory=True)
    return ols_config(OLS / "conf/httpd_config.conf")


def admin_vhost(domain):
    path = P(vhost_mapping(main_config().read_text(), domain))
    ols_config(path.parent.parent, directory=True)
    ols_config(path.parent, directory=True)
    return ols_config(path)


def blank_website(domain):
    path = admin_vhost(domain)
    root = P("/home") / domain / "public_html"
    if root.resolve() != root or not root.is_dir():
        raise Stop("Expected a dedicated CyberPanel document root")
    # Do not take over an existing app or WordPress installation.
    for child in root.iterdir():
        if child.is_symlink() or (child.name not in {"index.html", ".well-known"} and
                                  not (child.name == ".htaccess" and child.is_file() and child.stat().st_size == 0)):
            raise Stop("Website is not an unused CyberPanel document root")
    return path


def websites():
    root = OLS / "conf/vhosts"
    result = []
    if root.is_dir():
        for item in sorted(root.iterdir()):
            if domain_name(item.name):
                try:
                    blank_website(item.name)
                    result.append(item.name)
                except (Stop, OSError):
                    continue
    return result


def runtimes():
    if not RUNTIMES.exists():
        return []
    trusted(RUNTIMES, directory=True)
    result = []
    for path in sorted(RUNTIMES.iterdir()):
        version = path.name.split("-linux-")[0].removeprefix("node-")
        if not match(VERSION, version):
            continue
        if path.name == runtime_package(version, platform.machine()):
            trusted(path, directory=True)
            trusted(path / "bin", directory=True)
            trusted(path / "bin/node")
            result.append(version)
    return result


def private_text(path):
    return trusted(path, private=True).read_text()


def private_proxy_copies(path, key):
    trusted(path, private=True)
    for copy in path.parent.glob("vhost.conf*"):
        if copy == path:
            continue
        ols_config(copy)
        if copy.stat().st_size > 4_000_000:
            raise Stop("Unexpected virtual host config copy")
        if key.encode() in copy.read_bytes():
            trusted(copy, private=True)


def php_gateway_receipt(site):
    return CONFIG / (".php-gateway-" + site + ".json")


def php_gateway_r3_receipt(site):
    return CONFIG / (".php-gateway-" + site + ".r3.json")


def has_php_gateway(site):
    return any(path.exists() or path.is_symlink() for path in
               (php_gateway_receipt(site), php_gateway_r3_receipt(site)))


def php_gateway_file(path, mode, gid=None, is_directory=False):
    if path.resolve() != path:
        raise Stop("Symlinked PHP gateway path: " + path.name)
    info = path.lstat()
    if (info.st_uid != 0 or stat.S_IMODE(info.st_mode) != mode
            or (gid is not None and info.st_gid != gid)
            or not (stat.S_ISDIR(info.st_mode) if is_directory else stat.S_ISREG(info.st_mode))
            or (not is_directory and info.st_nlink != 1)):
        raise Stop("Unsafe PHP gateway ownership or mode: " + path.name)
    return path


def normalized_gateway_evidence(observations):
    if (not isinstance(observations, list) or len(observations) != 22
            or any(not isinstance(row, dict) or row.get("pass") is not True
                   or row.get("outcome") not in ("normalized-valid", "upstream-rejected", "edge-rejected")
                   or (row.get("status") != 200 if row.get("outcome") == "normalized-valid"
                       else row.get("status") not in (400, 403)) for row in observations)
            or len({row.get("case") for row in observations}) != 22):
        raise Stop("Incomplete PHP gateway normalized-header evidence")


def php_gateway_baseline(service):
    """Verify the original R2 receipt and all unchanged ingress invariants."""
    receipt = load(trusted(php_gateway_receipt(service.site), private=True))
    domain = service.c["domain"]
    port = service.c["port"]
    home = PHP_GATEWAY_HOME / domain
    gateway = home / "public_html/cr-bridge-gateway.php"
    private = home / ".cr-bridge-php-gateway"
    secret = private / "proxy-key"
    backup = CONFIG / (".php-gateway-" + service.site + ".original")
    path = admin_vhost(domain)
    expected = {"schema": 1, "kind": "php-gateway-lab", "phase": "verified",
                "contract": "normalized-header-v2", "checks": 81,
                "domain": domain, "port": port, "vhost": str(path),
                "gateway": str(gateway), "credential": str(secret),
                "original_backup": str(backup), "gateway_sha256": PHP_GATEWAY_R2_SHA256}
    if (not service.c["https_health"] or "proxy-key" not in service.c["credentials"]
            or any(receipt.get(name) != value for name, value in expected.items())):
        raise Stop("PHP gateway R2 receipt is not accepted")
    normalized_gateway_evidence(receipt.get("normalized_observations"))
    if (digest(path) != receipt.get("candidate")
            or digest(trusted(backup, private=True)) != receipt.get("original")):
        raise Stop("PHP gateway configuration or baseline changed")
    main = main_config()
    if digest(main) != receipt.get("main"):
        bridge_scope(service)
        original_main = trusted(CONFIG / (".proxy-" + service.site + ".main-original"), private=True)
        original_bytes = original_main.read_bytes()
        if hashlib.sha256(original_bytes).hexdigest() != receipt.get("main"):
            raise Stop("PHP gateway original main baseline changed")
        additions = added_cyberpanel_vhosts(original_bytes.decode(), main.read_bytes().decode(), domain)
        if not additions:
            raise Stop("Unrecognized OLS main configuration change")
        for added_domain in additions:
            admin_vhost(added_domain)
        print("[PASS] OLS main differs only by standard additive CyberPanel websites")
    previous = load(trusted(CONFIG / (".proxy-" + service.site + ".json"), private=True))
    if (previous.get("phase") != "restored" or previous.get("path") != str(path)
            or previous.get("original") != receipt["original"]
            or previous.get("main_original") != receipt["main"]):
        raise Stop("Old OLS proxy recovery is not settled")
    config = path.read_text()
    users = set(re.findall(r"(?m)^\s*extUser\s+([A-Za-z0-9_-]+)\s*$", config))
    groups = set(re.findall(r"(?m)^\s*extGroup\s+([A-Za-z0-9_-]+)\s*$", config))
    if (config.count("# BEGIN CR-BRIDGE PHP GATEWAY") != 1
            or users != {receipt.get("php_user")} or len(groups) != 1):
        raise Stop("PHP gateway handler identity changed")
    account = pwd.getpwnam(next(iter(users)))
    group = grp.getgrnam(next(iter(groups)))
    if (account.pw_uid < 1000 or group.gr_gid < 1000 or account.pw_gid != group.gr_gid
            or group.gr_gid != receipt.get("php_gid")
            or account.pw_name in (service.build.pw_name, service.service.pw_name)
            or group.gr_gid in (service.build.pw_gid, service.service.pw_gid)
            or any(u.pw_gid == group.gr_gid and u.pw_uid != account.pw_uid for u in pwd.getpwall())
            or any(u != account.pw_name for u in group.gr_mem)):
        raise Stop("PHP gateway credential group is not dedicated")
    php_gateway_file(private, 0o750, group.gr_gid, is_directory=True)
    php_gateway_file(secret, 0o640, group.gr_gid)
    php_gateway_file(gateway, 0o644)
    key = private_text(CONFIG / (service.site + ".credentials") / "proxy-key").strip()
    if (not match(DIGEST, key) or digest(secret) != receipt.get("credential_digest")
            or not hmac.compare_digest(secret.read_bytes(), (key + "\n").encode())):
        raise Stop("PHP gateway credential changed")
    for copy in sorted(path.parent.glob("vhost.conf*")):
        ols_config(copy)
        info = copy.lstat()
        if info.st_nlink != 1 or info.st_size > 4_000_000:
            raise Stop("Unexpected OLS configuration copy: " + copy.name)
        if key.encode() in copy.read_bytes():
            raise Stop("Current PHP gateway key in OLS configuration copy: " + copy.name)
    return gateway


def bridge_scope(service):
    if (service.site != BRIDGE_SITE or service.c["domain"] != BRIDGE_DOMAIN
            or service.c["port"] != 3792
            or service.c["repository"] != "git@github.com:crinfinity/cr-notification-bridge.git"
            or service.c["branch"] != "feature/p01-discord-core"):
        raise Stop("R3 migration is limited to the approved Bridge profile")


def r3_receipt_evidence(service):
    bridge_scope(service)
    path = php_gateway_r3_receipt(service.site)
    receipt = load(trusted(path, private=True))
    expected = {"schema": 1, "kind": "php-gateway-r3", "phase": "verified",
                "domain": service.c["domain"], "port": service.c["port"],
                "contract": "normalized-header-v3", "gateway_sha256": PHP_GATEWAY_R3_SHA256,
                "r2_receipt_sha256": digest(trusted(php_gateway_receipt(service.site), private=True)),
                "legacy_checks": 81, "checks": 81 + len(r3_case_names()),
                "passkey_cases": sorted(r3_case_names())}
    if any(receipt.get(name) != value for name, value in expected.items()):
        raise Stop("PHP gateway R3 receipt is not accepted")
    rows = receipt.get("normalized_observations")
    normalized_gateway_evidence(rows)
    if {row["case"] for row in rows} != r3_normalized_names():
        raise Stop("Incomplete R3 normalized-header cases")
    invalid_labels = ("duplicate identical invalid", "duplicate distinct invalid",
                      "mixed-case duplicate invalid", "HTTP2 duplicate invalid")
    if any(row["outcome"] == "normalized-valid" and row["case"].endswith(invalid_labels)
           for row in rows):
        raise Stop("Invalid-only normalized credential accepted")
    return path


def php_gateway_gate(service):
    gateway = php_gateway_baseline(service)
    r3 = php_gateway_r3_receipt(service.site)
    if r3.exists() or r3.is_symlink():
        r3_receipt_evidence(service)
        if digest(gateway) != PHP_GATEWAY_R3_SHA256:
            raise Stop("PHP gateway R3 source changed")
        version = 3
    else:
        if digest(gateway) != PHP_GATEWAY_R2_SHA256:
            raise Stop("PHP gateway R2 source changed; unverified R3 is not accepted")
        version = 2
    print(f"[PASS] PHP gateway R{version} receipt, configuration and credential isolation verified")
    return version


def managed_environment(service):
    env = private_text(CONFIG / (service.site + ".env"))
    values = {}
    for line in env.splitlines():
        if not line:
            continue
        name, sep, value = line.partition("=")
        if not sep or name in values or environment_line(name, value) != line:
            raise Stop("Invalid managed environment")
        values[name] = value
    return values


def passkey_flag(service):
    if getattr(service, "site", None) != BRIDGE_SITE:
        return False
    value = managed_environment(service).get("CR_PASSKEYS_ENABLED", "0")
    if value not in ("0", "1"):
        raise Stop("CR_PASSKEYS_ENABLED must be 0 or 1")
    return value == "1"


def require_passkey_release(service, commit):
    if not passkey_flag(service):
        return
    if php_gateway_gate(service) != 3:
        raise Stop("Passkeys require verified R3 ingress")
    verify_bridge_release(service, commit)


def verify_bridge_release(service, commit):
    bridge_scope(service)
    target = service.verify(commit)
    try:
        for name, expected in (("r2.php", PHP_GATEWAY_R2_SHA256), ("r3.php", PHP_GATEWAY_R3_SHA256)):
            artifact = trusted(target / "deploy/php-gateway" / name)
            if digest(artifact) != expected:
                raise Stop("Bridge gateway artifact mismatch")
        trusted(target / "dist/src/console/passkeys.js")
    except OSError as error:
        raise Stop("Release is not Passkey-compatible") from error
    return target


def require_bridge_maintenance(service):
    bridge_scope(service)
    service.installed_unit()
    current = service.current_commit()
    if not current or current != service.state.get("published") or service.state.get("phase") == "switching":
        raise Stop("Resolve application release state before gateway maintenance")
    if (run(["systemctl", "show", service.unit, "-p", "ActiveState", "--value"], capture=True) != "inactive"
            or run(["systemctl", "show", service.unit, "-p", "UnitFileState", "--value"], capture=True) != "disabled"
            or service.listeners()):
        raise Stop("Gateway maintenance requires stopped, disabled service and free listener")
    return current


def set_passkey_mode(service, value):
    if value not in ("0", "1"):
        raise Stop("Specify passkeys-mode 0 or 1")
    current = require_bridge_maintenance(service)
    values = managed_environment(service)
    if value == "1":
        wizard_gate(service)
        if php_gateway_gate(service) != 3:
            raise Stop("Passkeys require verified R3 ingress")
        verify_bridge_release(service, current)
    values["CR_PASSKEYS_ENABLED"] = value
    atomic(CONFIG / (service.site + ".env"), "\n".join(environment_line(k, v) for k, v in values.items()) + "\n")
    print("[PASS] Passkey flag saved; service remains stopped")


R3_POST_LIMITS = {
    "/api/passkeys/login/options": 2048,
    "/api/passkeys/login/verify": 32768,
    "/api/passkeys/register/options": 2048,
    "/api/passkeys/register/verify": 32768,
    "/api/passkeys/revoke": 2048,
    "/api/passkeys/step-up/options": 2048,
    "/api/passkeys/step-up/verify": 32768,
}


def r3_passkey_matrix(check):
    # Fixture values only. The live Node process is stopped during this matrix.
    cookie = "Cookie: __Host-cr_console=" + "c" * 64
    write = ("Content-Type: application/json", "Origin: https://" + BRIDGE_DOMAIN, "X-CR-Console: 1")
    session = write + (cookie,)
    body = b'{"lab":true}'
    check("Passkey list", path="/api/passkeys", headers=(cookie,))
    check("Passkey list without session", path="/api/passkeys", status=(401,))
    check("Passkey list HEAD", path="/api/passkeys", method="HEAD", status=(403,), upstream=False)
    check("Passkey list query", path="/api/passkeys?x=1", headers=(cookie,), status=(403,), upstream=False)
    check("Passkey list POST", path="/api/passkeys", method="POST", headers=session, body=body, status=(404,), upstream=False)
    for path, limit in R3_POST_LIMITS.items():
        name = "Passkey " + path
        check(name + " POST", path=path, method="POST", headers=session, body=body)
        check(name + " session boundary", path=path, method="POST", headers=write, body=body,
              status=(200,) if path.startswith("/api/passkeys/login/") else (401,))
        check(name + " body boundary", path=path, method="POST", headers=session, body=b"x" * limit,
              verify=lambda h, d, n=limit: d.get("body_length") == n)
        check(name + " body overflow", path=path, method="POST", headers=session, body=b"x" * (limit + 1),
              status=(413,), upstream=False)
        check(name + " query", path=path + "?x=1", method="POST", headers=session, body=body,
              status=(403,), upstream=False)
        check(name + " GET denied", path=path, headers=(cookie,), status=(404,), upstream=False)
    path = "/api/passkeys/login/options"
    check("Passkey wrong Origin", path=path, method="POST", headers=(write[0], "Origin: https://evil.test", write[2]), body=body, status=(403,))
    check("Passkey missing CSRF", path=path, method="POST", headers=write[:2], body=body, status=(403,))
    check("Passkey cross-site", path=path, method="POST", headers=write+("Sec-Fetch-Site: cross-site",), body=body, status=(403,))
    check("Passkey wrong media", path=path, method="POST", headers=("Content-Type: text/plain", *write[1:]), body=body, status=(415,), upstream=False)
    check("Passkey unknown route", path="/api/passkeys/unknown", method="POST", headers=session, body=body, status=(404,), upstream=False)
    check("Passkey HTTP2 login cookie", path="/api/passkeys/login/verify", method="POST", headers=write, body=body, http2=True,
          verify=lambda h,d: h["set-cookie"] == ["__Host-cr_console="+"c"*64+"; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=28800"])
    path = "/api/zalo/webhook-management"
    good = {"action":"status","confirm":"STATUS","proof":"d"*64}
    encode = lambda value: json.dumps(value, separators=(",", ":")).encode()
    check("Passkey management proof", path=path, method="POST", headers=session, body=encode(good))
    check("Passkey management wrong proof", path=path, method="POST", headers=session, body=encode({**good,"proof":"f"*64}), status=(403,))
    check("Passkey management mixed authority", path=path, method="POST", headers=session+("X-CR-Zalo-Admin-Key: "+"b"*64,), body=encode(good), status=(403,))
    check("Passkey management without session", path=path, method="POST", headers=write, body=encode(good), status=(401,))
    check("Passkey management malformed proof", path=path, method="POST", headers=session, body=encode({**good,"proof":"bad"}), status=(403,), upstream=False)
    check("Passkey management extra field", path=path, method="POST", headers=session, body=encode({**good,"extra":True}), status=(403,), upstream=False)


def r3_case_names():
    cases = []
    r3_passkey_matrix(lambda name, **kwargs: cases.append(name))
    return cases


def r3_normalized_names():
    names = ("duplicate identical valid", "duplicate identical invalid", "duplicate distinct invalid",
             "same-case valid then invalid", "same-case invalid then valid",
             "mixed-case valid then invalid", "mixed-case invalid then valid", "mixed-case duplicate invalid",
             "HTTP2 duplicate valid", "HTTP2 duplicate invalid", "HTTP2 conflicting duplicate")
    return {prefix + " " + name for prefix in ("Webhook", "Admin") for name in names}


def legacy_gateway_health():
    result = {}
    for domain in ("corewoo.crinfinity.com", "ohokafc.crinfinity.com",
                   "qrorder-central.crinfinity.com", "qrorder-store.crinfinity.com"):
        status = run(["curl", "--noproxy", "*", "-sS", "--max-time", "12", "-o", "/dev/null",
                      "-w", "%{http_code}", "https://" + domain], timeout=15, capture=True)
        result[domain] = status
        print("[HEALTH]", domain, status, flush=True)
    if any(status != "200" for status in result.values()):
        raise Stop("Legacy website baseline unhealthy")
    return result


def qualify_gateway_r3(service):
    # Do not start the actual app or access the database while qualifying ingress.
    if not re.search(r"(?m)^Features:.*\bHTTP2\b", run(["curl", "--version"], capture=True)):
        raise Stop("HTTP/2 client required for R2/R3 matrix")
    key = private_text(CONFIG / (service.site + ".credentials") / "proxy-key").strip()
    if not match(DIGEST, key):
        raise Stop("Invalid existing proxy credential")
    nonce = secrets.token_hex(16)
    proc = subprocess.Popen(["sudo", "-u", service.c["service_user"], "--", "/usr/bin/python3", "-B",
                             str(P(__file__).resolve()), "_gateway-r3-probe", nonce],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            text=True, start_new_session=True, cwd="/")
    try:
        proc.stdin.write(key + "\n")
        proc.stdin.close()
        if not select.select([proc.stdout], [], [], 10)[0] or proc.stdout.readline().strip() != "READY":
            raise Stop("Temporary R3 probe failed to start")
        return gateway_r3_matrix(key, nonce)
    finally:
        with contextlib.suppress(ProcessLookupError):
            os.killpg(proc.pid, signal.SIGTERM)
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGKILL)
            proc.wait(timeout=5)
        proc.stdout.close()


def restore_gateway_r2(service, commit):
    require_bridge_maintenance(service)
    if passkey_flag(service):
        raise Stop("Disable Passkeys before restoring R2")
    if commit not in (service.state.get("prepared"), service.state.get("published"), service.state.get("previous")):
        raise Stop("Use a recorded compatible release")
    target = verify_bridge_release(service, commit)
    gateway = php_gateway_baseline(service)
    r3 = php_gateway_r3_receipt(service.site)
    if digest(gateway) not in (PHP_GATEWAY_R2_SHA256, PHP_GATEWAY_R3_SHA256):
        raise Stop("Unknown installed gateway bytes; recovery held")
    if r3.exists() or r3.is_symlink():
        r3_receipt_evidence(service)
    source = target / "deploy/php-gateway/r2.php"
    # A known interrupted replacement is recoverable without fabricating a receipt.
    atomic(gateway, source.read_text(), 0o644)
    if digest(gateway) != PHP_GATEWAY_R2_SHA256:
        raise Stop("Restored R2 source mismatch")
    if r3.exists():
        # Preserve accepted R3 evidence outside the active receipt path.
        retired = r3.with_name(r3.name + ".retired-" + secrets.token_hex(8))
        os.replace(r3, retired)
    wizard_gate(service)
    print("[PASS] Original R2 restored; service remains stopped")


def migrate_gateway_r3(service, commit):
    require_bridge_maintenance(service)
    if passkey_flag(service):
        raise Stop("Passkeys must be off during gateway maintenance")
    if commit != BRIDGE_RELEASE or service.state.get("prepared") != commit:
        raise Stop("Prepare the approved Bridge release before R3 migration")
    target = verify_bridge_release(service, commit)
    wizard_gate(service)
    if php_gateway_gate(service) == 3:
        print("[PASS] Verified R3 already installed")
        return
    gateway = php_gateway_baseline(service)
    prior = digest(trusted(php_gateway_receipt(service.site), private=True))
    r3 = php_gateway_r3_receipt(service.site)
    baseline = legacy_gateway_health()
    if digest(gateway) != PHP_GATEWAY_R2_SHA256 or r3.exists() or r3.is_symlink():
        raise Stop("Gateway changed before replacement")
    try:
        atomic(gateway, (target / "deploy/php-gateway/r3.php").read_text(), 0o644)
        if digest(gateway) != PHP_GATEWAY_R3_SHA256:
            raise Stop("R3 source mismatch")
        count, observations = qualify_gateway_r3(service)
        if count != 81 + len(r3_case_names()):
            raise Stop("Incomplete R3 qualification")
        normalized_gateway_evidence(observations)
        if {row["case"] for row in observations} != r3_normalized_names():
            raise Stop("Incomplete normalized cases")
        invalid_labels = ("duplicate identical invalid", "duplicate distinct invalid",
                          "mixed-case duplicate invalid", "HTTP2 duplicate invalid")
        if any(row["outcome"] == "normalized-valid" and row["case"].endswith(invalid_labels)
               for row in observations):
            raise Stop("Invalid-only normalized credential accepted")
        require_bridge_maintenance(service)
        php_gateway_baseline(service)
        if (digest(gateway) != PHP_GATEWAY_R3_SHA256
                or digest(trusted(php_gateway_receipt(service.site), private=True)) != prior
                or r3.exists() or r3.is_symlink() or legacy_gateway_health() != baseline):
            raise Stop("Gateway or legacy health changed")
        receipt = {"schema":1, "kind":"php-gateway-r3", "phase":"verified",
                   "domain":BRIDGE_DOMAIN, "port":3792, "contract":"normalized-header-v3",
                   "gateway_sha256":PHP_GATEWAY_R3_SHA256, "r2_receipt_sha256":prior,
                   "legacy_checks":81, "checks":count, "passkey_cases":sorted(r3_case_names()),
                   "normalized_observations":observations}
        atomic(r3, json.dumps(receipt, indent=2) + "\n")
        wizard_gate(service)
        print("[PASS] Verified R3 retained; application and Passkey flag unchanged")
    except BaseException:
        # Never overwrite unknown bytes or drifted receipt/config. Interrupted
        # processes leave an unaccepted R3; the explicit restore command is safe
        # only with the same verified artifacts and stopped service.
        try:
            if digest(trusted(php_gateway_receipt(service.site), private=True)) != prior:
                raise Stop("Original receipt changed")
            restore_gateway_r2(service, commit)
        except (Stop, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired):
            print("[FAIL] R3 recovery held; inspect unchanged private receipts", file=sys.stderr)
        raise


def gateway_r3_probe(args):
    """Temporary isolated backend; never reads the business DB or provider tokens."""
    import hmac
    import json
    import os
    import secrets
    import sys
    from http.server import BaseHTTPRequestHandler, HTTPServer

    if os.geteuid() == 0 or len(args) != 1:
        raise Stop("R3 probe must run as non-root")
    key = sys.stdin.readline(80).strip()
    nonce = args[0]
    if not match(DIGEST, key) or not match(r"[a-f0-9]{32}", nonce):
        raise Stop("Invalid R3 probe inputs")
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def handle_request(self):
            headers = self.headers
            values = headers.get_all('X-CR-Proxy-Key') or []
            valid = (headers.get_all('Host') == ['bot.crinfinity.com'] and
                     headers.get_all('X-Forwarded-Proto') == ['https'] and
                     not headers.get_all('X-Forwarded-Scheme') and len(values) == 1 and
                     hmac.compare_digest(values[0], key))
            code = 200 if valid else 418
            body = b''
            if self.command == 'POST':
                n = int(headers.get('Content-Length', '0'))
                if n < 0 or n > 143360:
                    code = 413
                else:
                    body = self.rfile.read(n)
                if self.path == '/webhooks/zalo' and headers.get_all('X-Bot-Api-Secret-Token') != ['a'*64]:
                    code = 403
                if self.path == '/api/zalo/webhook-management':
                    try:
                        command = json.loads(body)
                    except ValueError:
                        command = {}
                    proof_path = isinstance(command, dict) and 'proof' in command
                    if proof_path:
                        if headers.get_all('X-CR-Zalo-Admin-Key'):
                            code = 403
                        elif headers.get_all('Cookie') != ['__Host-cr_console='+'c'*64]:
                            code = 401
                        elif command != {'action':'status','confirm':'STATUS','proof':'d'*64}:
                            code = 403
                    elif headers.get_all('X-CR-Zalo-Admin-Key') != ['b'*64]:
                        code = 403
                    elif headers.get_all('Cookie') != ['__Host-cr_console='+'c'*64]:
                        code = 401
                if self.path.startswith('/api/') and (headers.get_all('Origin') != ['https://bot.crinfinity.com'] or headers.get_all('X-CR-Console') != ['1']):
                    code = 403
            if (self.path == '/api/overview' or
                    (self.path.startswith('/api/passkeys') and self.path not in
                     ('/api/passkeys/login/options','/api/passkeys/login/verify'))):
                if headers.get_all('Cookie') != ['__Host-cr_console='+'c'*64]:
                    code = 401
            if self.path.startswith('/api/') and headers.get('Sec-Fetch-Site') == 'cross-site':
                code = 403
            if self.path == '/api/records?limit=10':
                pass
            elif self.path.startswith('/api/records'):
                code = 400
            payload = json.dumps({'lab': nonce, 'fresh': secrets.token_hex(8), 'path': self.path, 'method': self.command,
                                  'body_ok': body == b'{"lab":true}', 'body_length': len(body)}).encode()
            self.send_response(code)
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Security-Policy', "default-src 'self'")
            self.send_header('Strict-Transport-Security', 'max-age=31536000')
            if self.path in ('/api/login','/api/passkeys/login/verify') and code == 200:
                self.send_header('Set-Cookie', '__Host-cr_console='+'c'*64+'; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=28800')
            if self.path == '/api/logout' and code == 200:
                self.send_header('Set-Cookie', '__Host-cr_console=; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=0')
            if self.path == '/sw.js':
                self.send_header('Service-Worker-Allowed', '/')
            self.send_header('Content-Length', str(len(payload)))
            self.end_headers()
            if self.command != 'HEAD':
                self.wfile.write(payload)
        do_GET = do_POST = do_HEAD = handle_request
    class Server(HTTPServer):
        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(4)
            return sock, address
    with Server(('127.0.0.1', 3792), Handler) as server:
        print('READY', flush=True)
        server.timeout = 1
        deadline = time.monotonic() + 600
        while time.monotonic() < deadline:
            server.handle_request()


def gateway_r3_matrix(key, nonce):
    # Original R2 81-case matrix, followed by the additional R3 cases.
    DOMAIN = BRIDGE_DOMAIN
    def command(args, **kwargs):
        return subprocess.run(list(map(str, args)), check=False, **kwargs)
    failures=[]; count=0; fresh=set(); normalized=[]
    def check(name,scheme='https',path='/',headers=(),method='GET',body=None,status=(200,),upstream=True,verify=None,auth_case=None,http2=False):
        nonlocal count
        count+=1
        port=443 if scheme=='https' else 80
        argv=['curl','--noproxy','*','--http2' if http2 else '--http1.1','--silent','--show-error','--max-time','12','--max-filesize','1048576','--include','--resolve',f'{DOMAIN}:{port}:127.0.0.1','--path-as-is']
        if method=='HEAD': argv+=['--head']
        if body is not None: argv+=['--data-binary','@-']
        elif method=='POST': argv+=['-X','POST']
        for h in headers: argv+=['-H',h]
        argv+=[scheme+'://'+DOMAIN+path]
        try:
            proc=command(argv,input=body,capture_output=True,timeout=15)
            raw=proc.stdout
            head,_,payload=raw.partition(b'\r\n\r\n')
            # No Expect handshake for normal fixtures; skip interim 100 if any.
            while head.startswith(b'HTTP/1.1 100') and b'\r\n\r\n' in payload:
                head,_,payload=payload.partition(b'\r\n\r\n')
            found=re.match(rb'HTTP/(?:1\.[01]|2) (\d{3})',head)
            code=int(found.group(1)) if found else 0
            hm=collections.defaultdict(list)
            for line in head.split(b'\r\n')[1:]:
                if b':' in line:
                    n,v=line.split(b':',1);hm[n.decode('ascii','ignore').lower()].append(v.decode('ascii','ignore').strip())
            try: data=json.loads(payload)
            except (ValueError,UnicodeError): data={}
            hit=isinstance(data,dict) and data.get('lab')==nonce
            if method=='HEAD' and upstream: hit='content-security-policy' in hm
            transport_ok=proc.returncode==0 and key.encode() not in raw
            if http2:
                transport_ok=transport_ok and head.startswith(b'HTTP/2 ')
            outcome=''
            if auth_case is not None:
                # 200 is allowed only for a test that actually supplies the valid
                # fixture credential, and ONLY if the independent probe confirms
                # one exact authenticated value. Invalid-only cases never allow 200.
                accepted=auth_case=='valid-present' and code==200 and hit
                rejected=code in (400,403)
                ok=transport_ok and (accepted or rejected)
                outcome='normalized-valid' if accepted else ('upstream-rejected' if hit else 'edge-rejected') if rejected else 'unexpected'
            else:
                ok=transport_ok and code in status and hit==upstream
            if hit and method!='HEAD' and isinstance(data,dict):
                ok=ok and data.get('path')==path and data.get('method')==method and data.get('fresh') not in fresh
                fresh.add(data.get('fresh'))
                if body==b'{"lab":true}': ok=ok and data.get('body_ok') is True
            if hit: ok=ok and bool(hm['cache-control']) and all(v.lower()=='no-store' for v in hm['cache-control'])
            if verify: ok=ok and verify(hm,data)
            suffix=f', normalized={outcome}' if auth_case is not None else ''
            if auth_case is not None:
                normalized.append({'case':name,'status':code,'upstream':hit,'outcome':outcome,'pass':bool(ok)})
            print(f"[{'PASS' if ok else 'FAIL'}] {name}: HTTP {code}, upstream={hit}{suffix}",flush=True)
            if not ok: failures.append(name)
        except (OSError,subprocess.TimeoutExpired,TypeError,ValueError):
            print('[FAIL] '+name+': transport/response error',flush=True);failures.append(name)
        time.sleep(0.3)
    redirect=lambda h,d: h['location']==['https://'+DOMAIN+'/']
    check('HTTPS root')
    check('HTTPS forged key/scheme',headers=('X-CR-Proxy-Key: fake','X-CR-Proxy-Key: another','X-Forwarded-Proto: http','X-Forwarded-Scheme: https'))
    check('HTTPS duplicate forwarded proto',headers=('X-Forwarded-Proto: http','X-Forwarded-Proto: https'))
    check('HTTPS HEAD',method='HEAD')
    check('HTTPS fresh root')
    check('Query preservation',path='/api/records?limit=10')
    check('Static asset route',path='/assets/index-lab.js')
    check('Service worker header',path='/sw.js',verify=lambda h,d: h['service-worker-allowed']==['/'])
    write=('Content-Type: application/json','Origin: https://'+DOMAIN,'X-CR-Console: 1')
    body=b'{"lab":true}'
    check('Login JSON and secure cookie',path='/api/login',headers=write,method='POST',body=body,verify=lambda h,d: h['set-cookie']==['__Host-cr_console='+'c'*64+'; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=28800'])
    check('Session cookie forwarded',path='/api/overview',headers=('Cookie: __Host-cr_console='+'c'*64,))
    check('Unauthenticated API status',path='/api/overview',status=(401,))
    check('Logout cookie',path='/api/logout',headers=write,method='POST',body=body,verify=lambda h,d: h['set-cookie']==['__Host-cr_console=; Path=/; HttpOnly; SameSite=Strict; Secure; Max-Age=0'])
    check('Cross-origin CSRF rejected',path='/api/login',headers=('Content-Type: application/json','Origin: https://evil.test','X-CR-Console: 1'),method='POST',body=body,status=(403,))
    check('Sec-Fetch-Site forwarded',path='/api/session',headers=('Sec-Fetch-Site: cross-site',),status=(403,))
    webhook=('Content-Type: application/json','X-Bot-Api-Secret-Token: '+'a'*64)
    check('Webhook JSON',path='/webhooks/zalo',headers=webhook,method='POST',body=body)
    check('Webhook wrong secret',path='/webhooks/zalo',headers=('Content-Type: application/json','X-Bot-Api-Secret-Token: '+'d'*64),method='POST',body=body,status=(403,))
    def credential_matrix(label,path,base,header,valid):
        good=valid*64; bad='d'*64; other='e'*64
        def run_case(name,fields,auth_case=None,status=(403,),upstream=False,http2=False):
            check(label+' '+name,path=path,headers=base+tuple(fields),method='POST',body=body,
                  status=status,upstream=upstream,auth_case=auth_case,http2=http2)
        run_case('missing credential',())
        run_case('malformed credential',(header+': invalid',))
        run_case('merged identical',(header+': '+good+', '+good,))
        run_case('merged conflicting',(header+': '+good+', '+bad,))
        run_case('duplicate identical valid',(header+': '+good,header+': '+good),'valid-present')
        run_case('duplicate identical invalid',(header+': '+bad,header+': '+bad),'invalid-only')
        run_case('duplicate distinct invalid',(header+': '+bad,header+': '+other),'invalid-only')
        run_case('same-case valid then invalid',(header+': '+good,header+': '+bad),'valid-present')
        run_case('same-case invalid then valid',(header+': '+bad,header+': '+good),'valid-present')
        run_case('mixed-case valid then invalid',(header+': '+good,header.lower()+': '+bad),'valid-present')
        run_case('mixed-case invalid then valid',(header+': '+bad,header.lower()+': '+good),'valid-present')
        run_case('mixed-case duplicate invalid',(header+': '+bad,header.lower()+': '+other),'invalid-only')
        run_case('HTTP2 valid',(header+': '+good,),status=(200,),upstream=True,http2=True)
        run_case('HTTP2 wrong',(header+': '+bad,),status=(403,),upstream=True,http2=True)
        run_case('HTTP2 duplicate valid',(header+': '+good,header+': '+good),'valid-present',http2=True)
        run_case('HTTP2 duplicate invalid',(header+': '+bad,header+': '+other),'invalid-only',http2=True)
        run_case('HTTP2 conflicting duplicate',(header+': '+good,header+': '+bad),'valid-present',http2=True)
    credential_matrix('Webhook','/webhooks/zalo',('Content-Type: application/json',),'X-Bot-Api-Secret-Token','a')
    check('Webhook query rejected',path='/webhooks/zalo?x=1',headers=webhook,method='POST',body=body,status=(403,),upstream=False)
    check('Webhook body limit',path='/webhooks/zalo',headers=webhook,method='POST',body=b'x'*32769,status=(413,),upstream=False)
    check('Webhook media type',path='/webhooks/zalo',headers=('Content-Type: text/plain','X-Bot-Api-Secret-Token: '+'a'*64),method='POST',body=body,status=(415,),upstream=False)
    admin_base=write+('Cookie: __Host-cr_console='+'c'*64,)
    admin_header=('X-CR-Zalo-Admin-Key: '+'b'*64,)
    check('Admin header',path='/api/zalo/webhook-management',headers=admin_base+admin_header,method='POST',body=body)
    check('Admin without session',path='/api/zalo/webhook-management',headers=write+admin_header,method='POST',body=body,status=(401,))
    check('Admin invalid Origin',path='/api/zalo/webhook-management',headers=('Content-Type: application/json','Origin: https://evil.test','X-CR-Console: 1',admin_base[-1])+admin_header,method='POST',body=body,status=(403,))
    check('Admin without CSRF',path='/api/zalo/webhook-management',headers=(write[0],write[1],admin_base[-1])+admin_header,method='POST',body=body,status=(403,))
    credential_matrix('Admin','/api/zalo/webhook-management',admin_base,'X-CR-Zalo-Admin-Key','b')
    check('Large configuration payload',path='/api/zalo/configuration',headers=write,method='POST',body=b'{"lab":"'+b'x'*99990+b'"}',verify=lambda h,d:d.get('body_length')==100000)
    check('HTTP normal redirect',scheme='http',status=(301,),upstream=False,verify=redirect)
    check('HTTP fake key redirect',scheme='http',headers=('X-CR-Proxy-Key: fake',),status=(301,),upstream=False,verify=redirect)
    for hdr in ('X-Forwarded-Proto: https','X-Forwarded-Scheme: https','x-forwarded-proto: HTTPS','X-Forwarded-Proto: http'):
        check('HTTP forged '+hdr.split(':')[0]+' '+hdr.split(': ')[1],scheme='http',headers=(hdr,),status=(403,),upstream=False)
    check('HTTP duplicate proto',scheme='http',headers=('X-Forwarded-Proto: http','X-Forwarded-Proto: https'),status=(403,),upstream=False)
    check('HTTP forged POST',scheme='http',path='/webhooks/zalo',headers=webhook+('X-Forwarded-Proto: https',),method='POST',body=body,status=(403,),upstream=False)
    for i,path in enumerate(sensitive_probe_paths(nonce),1): check('Sensitive-file '+str(i),path=path,status=(403,),upstream=False)
    for scheme in ('http','https'): check('ACME '+scheme,scheme=scheme,path='/.well-known/acme-challenge/'+nonce,status=(403,404),upstream=False)
    check('Direct PHP entry denied',path='/cr-bridge-gateway.php',status=(404,),upstream=False)
    check('Unknown route denied',path='/unexpected',status=(404,),upstream=False)
    check('Secret path denied',path='/.cr-bridge-php-gateway/proxy-key',status=(404,),upstream=False)
    if count != 81:
        raise Stop('Unexpected R2 matrix coverage')
    r3_passkey_matrix(check)
    if count != 81 + len(r3_case_names()):
        raise Stop('Unexpected R3 matrix coverage')
    print(f'[MATRIX] {count-len(failures)}/{count} passed',flush=True)
    if failures: raise Stop('Runtime failures: '+', '.join(failures))
    print('[NORMALIZED] valid-present accepted='+str(sum(x['outcome']=='normalized-valid' for x in normalized))+'; rejected='+str(sum(x['outcome'].endswith('-rejected') for x in normalized)),flush=True)
    return count, normalized


def wizard_gate(service):
    """Only wizard-created services have the new setup gate; legacy CLI remains compatible."""
    draft_path = CONFIG / (".setup-" + service.site + ".json")
    if not draft_path.exists() and not draft_path.is_symlink():
        if has_php_gateway(service.site) or passkey_flag(service):
            raise Stop("PHP gateway requires its original wizard draft")
        return
    draft = load(trusted(draft_path, private=True))
    if draft.get("profile") != service.c:
        raise Stop("Wizard profile mismatch")
    for account in (service.build, service.service):
        if (draft["accounts"].get(account.pw_name) != [account.pw_uid, account.pw_gid]
                or os.getgrouplist(account.pw_name, account.pw_gid) != [account.pw_gid]):
            raise Stop("Wizard account identity or group changed")
    managed_environment(service)
    directory(CONFIG / (service.site + ".credentials"), 0o700)
    for name in service.c["credentials"]:
        if not private_text(CONFIG / (service.site + ".credentials") / name).strip():
            raise Stop("Empty service credential")
    if has_php_gateway(service.site):
        version = php_gateway_gate(service)
        if passkey_flag(service) and version != 3:
            raise Stop("Passkeys require verified R3 ingress")
        return
    if passkey_flag(service):
        raise Stop("Passkeys require verified R3 ingress")
    if service.c["https_health"]:
        receipt = load(trusted(CONFIG / (".proxy-" + service.site + ".json"), private=True))
        if receipt.get("phase") != "verified":
            raise Stop("Finish HTTPS proxy qualification in Setup Wizard")
        path = admin_vhost(service.c["domain"])
        if str(path) != receipt.get("path") or digest(path) != receipt.get("candidate"):
            raise Stop("Virtual host changed after proxy qualification")
        secret = CONFIG / (service.site + ".credentials") / receipt["credential"]
        if digest(secret) != receipt.get("credential_digest"):
            raise Stop("Proxy credential changed after qualification")
        main = main_config().read_text()
        if vhost_throttle(main, service.c["domain"]) != main:
            raise Stop("Site throttle configuration changed")
        private_proxy_copies(path, private_text(secret).strip())


class SetupWizard:
    def __init__(self, site):
        self.s = Service(site)
        self.site = site
        self.path = CONFIG / (".setup-" + site + ".json")
        self.env_path = CONFIG / (site + ".env")
        self.creds = CONFIG / (site + ".credentials")
        self.proxy_receipt = CONFIG / (".proxy-" + site + ".json")
        self.proxy_backup = CONFIG / (".proxy-" + site + ".original")
        self.main_backup = CONFIG / (".proxy-" + site + ".main-original")
        self.data = {}

    def save(self):
        atomic(self.path, json.dumps(self.data, indent=2) + "\n")

    def new(self):
        if self.s.cfg.exists() or self.s.cfg.is_symlink():
            raise Stop("Existing CLI-managed profile; automatic adoption is not supported")
        domains = websites()
        used = set()
        for path in CONFIG.glob("*.json"):
            if match(ID, path.stem):
                used.add(settings(load(trusted(path, private=True)))["domain"])
        for path in CONFIG.glob(".setup-*.json"):
            used.add(load(trusted(path, private=True))["base"]["domain"])
        domain = choose("Unused CyberPanel website", [d for d in domains if d not in used])
        version = choose("Installed isolated Node runtime", runtimes())
        repo = ask("GitHub repository (owner/name or SSH URL)").removeprefix("git@github.com:").removesuffix(".git")
        if not match(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
            raise Stop("Invalid repository")
        branch = ask("Branch", "main")
        commit = ask("Approved full commit SHA (synced to Windows Local)")
        if not match(SHA, commit):
            raise Stop("Full approved commit SHA required")
        base = settings(dict(schema=1, kind="node-service", domain=domain,
                             build_user=account_name(self.site, "b"), service_user=account_name(self.site, "r"),
                             repository="git@github.com:" + repo + ".git", branch=branch,
                             node_version=version, packages=["."], build_script="build",
                             entry="dist/main.js", args=[], port=3792, health_path="/healthz",
                             https_health=True, credentials=[]))
        print("\nDedicated accounts:", base["build_user"], base["service_user"])
        print("Repository:", base["repository"], branch, commit)
        print("Website:", domain, "| Node:", version)
        for name in (base["build_user"], base["service_user"]):
            self.reject_account_collision(name)
        if (BUILD_HOMES / self.site).exists() or (BUILD_HOMES / self.site).is_symlink():
            raise Stop("Existing build home; no automatic adoption")
        if not confirm("Save setup draft and create dedicated accounts"):
            raise Stop("Setup cancelled; no accounts created")
        self.data = {"base": base, "commit": commit, "accounts": {}, "generated": []}
        self.save()

    @staticmethod
    def reject_account_collision(name):
        for resolver in (pwd.getpwnam, grp.getgrnam):
            try:
                resolver(name)
            except KeyError:
                continue
            raise Stop("Existing account/group; no automatic adoption: " + name)

    def ensure_accounts(self):
        base = self.data["base"]
        for role, name in (("b", base["build_user"]), ("r", base["service_user"])):
            record = self.data["accounts"].get(name)
            home = BUILD_HOMES / self.site if role == "b" else P("/nonexistent")
            if record is None:
                self.reject_account_collision(name)
                if role == "b":
                    directory(BUILD_HOMES)
                    if home.exists() or home.is_symlink():
                        raise Stop("Existing build home")
                run(["useradd", "--system", "--user-group",
                     "--create-home" if role == "b" else "--no-create-home",
                     "--home-dir", home, "--shell", "/usr/sbin/nologin", "--", name])
                user = pwd.getpwnam(name)
                self.data["accounts"][name] = [user.pw_uid, user.pw_gid]
                if role == "b":
                    if home.resolve() != home or home.lstat().st_uid != user.pw_uid:
                        raise Stop("Unsafe created build home")
                    os.chmod(home, 0o700)
                self.save()
            else:
                user = pwd.getpwnam(name)
                if record != [user.pw_uid, user.pw_gid]:
                    raise Stop("Dedicated account identity changed")
            user = pwd.getpwnam(name)
            if (user.pw_uid == 0 or user.pw_gid == 0 or user.pw_dir != str(home)
                    or user.pw_shell != "/usr/sbin/nologin"
                    or os.getgrouplist(name, user.pw_gid) != [user.pw_gid]):
                raise Stop("Dedicated account is not isolated")
        self.s.c = base
        self.s.build, self.s.service = self.s.accounts(base)
        self.s.runtime = RUNTIMES / runtime_package(base["node_version"], platform.machine())
        self.s.check_runtime()

    def git_key(self):
        self.ensure_accounts()
        home = P(self.s.build.pw_dir)
        ssh_dir = home / ".ssh"
        key = ssh_dir / (self.site + "_deploy")
        known = ssh_dir / "known_hosts"
        if home.resolve() != home or home.lstat().st_uid != self.s.build.pw_uid or home.stat().st_mode & 0o077:
            raise Stop("Unsafe dedicated build home")
        if ssh_dir.is_symlink():
            raise Stop("Symlinked SSH directory")
        self.s.app(["install", "-d", "-m", "700", ssh_dir], "/")
        # Do not overwrite an existing key. All build-home writes run as build UID.
        if not key.exists() and not key.is_symlink():
            self.s.app(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", self.site, "-f", key], "/")
        info = key.lstat()
        if (key.resolve() != key or not stat.S_ISREG(info.st_mode) or
                info.st_uid != self.s.build.pw_uid or info.st_mode & 0o077):
            raise Stop("Unsafe deploy key")
        if known.exists() or known.is_symlink():
            info = known.lstat()
            if (known.resolve() != known or not stat.S_ISREG(info.st_mode)
                    or info.st_uid != self.s.build.pw_uid or info.st_mode & 0o077
                    or self.s.app(["cat", known], "/", capture=True) != GITHUB_HOST):
                raise Stop("Unexpected existing GitHub known_hosts; inspect pinned key")
        else:
            # tee as build user, never as root into an untrusted home.
            result = subprocess.run(list(map(str, self.s.app_command(["tee", known]))),
                                    input=GITHUB_HOST + "\n", text=True,
                                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
            if result.returncode:
                raise Stop("Cannot save GitHub host key")
            self.s.app(["chmod", "600", known], "/")
        public = self.s.app(["ssh-keygen", "-y", "-f", key], "/", capture=True)
        if not match(r"ssh-ed25519 [A-Za-z0-9+/=]+(?: [A-Za-z0-9_.-]+)?", public):
            raise Stop("Unexpected deploy public key")
        ssh = shlex.join(["ssh", "-i", str(key), "-o", "IdentitiesOnly=yes",
                          "-o", "StrictHostKeyChecking=yes", "-o", "BatchMode=yes",
                          "-o", "UserKnownHostsFile=" + str(known),
                          "-o", "GlobalKnownHostsFile=/dev/null", "-o", "HostKeyAlgorithms=ssh-ed25519"])
        self.git_env = {"GIT_SSH_COMMAND": ssh}
        if self.s.cfg.exists() and self.data.get("profile"):
            return
        repo = self.s.c["repository"]
        url = "https://github.com/" + repo.split(":", 1)[1].removesuffix(".git") + "/settings/keys"
        print("\nGitHub deploy key (PUBLIC only):\n" + public)
        print("Add as a READ-ONLY deploy key:", url)
        if not confirm("Deploy key added; verify repository access"):
            raise Stop("Setup saved. Resume Add Node service with the same ID")
        remote = self.s.app(["git", "ls-remote", "--exit-code", repo,
                             "refs/heads/" + self.s.c["branch"]], "/", self.git_env, True)
        if remote.split() != [self.data["commit"], "refs/heads/" + self.s.c["branch"]]:
            raise Stop("Remote branch tip differs from approved Local commit")
        print("[PASS] GitHub access and approved commit")

    def profile(self):
        if self.s.cfg.exists() or self.s.cfg.is_symlink():
            existing = settings(load(trusted(self.s.cfg, private=True)))
            if self.data.get("profile") != existing:
                raise Stop("Existing profile differs from wizard draft")
            return existing
        base = dict(self.data["base"])
        if "profile" not in self.data:
            defaults = {}
            template = None
            # Read only data templates from the exact approved Git commit as the build user.
            with tempfile.TemporaryDirectory(prefix=".setup-", dir=BUILD_HOMES) as tmp:
                staging = P(tmp)
                os.chmod(staging, 0o711)
                work = staging / "work"
                work.mkdir()
                os.chown(work, self.s.build.pw_uid, self.s.build.pw_gid)
                source = work / "source"
                self.s.app(["git", "clone", "--depth", "1", "--no-checkout", "--single-branch",
                            "--branch", base["branch"], "--", base["repository"], source], work, self.git_env)
                if self.s.app(["git", "rev-parse", "HEAD"], source, self.git_env, True) != self.data["commit"]:
                    raise Stop("Branch changed during setup")
                paths = self.s.app(["git", "ls-tree", "-r", "--name-only", "HEAD", "--", "deploy/cr-web"],
                                   source, self.git_env, True).splitlines()
                profile_path = "deploy/cr-web/node-service.example.json"
                if profile_path in paths:
                    value = self.s.app(["git", "show", "HEAD:" + profile_path], source, self.git_env, True)
                    if len(value) > 32768:
                        raise Stop("Oversized repository profile template")
                    template = settings(json.loads(value))
                env_paths = [p for p in paths if match(r"deploy/cr-web/[A-Za-z0-9_.-]+\.env\.example", p)]
                if len(env_paths) == 1:
                    value = self.s.app(["git", "show", "HEAD:" + env_paths[0]], source, self.git_env, True)
                    if len(value) > 16384:
                        raise Stop("Oversized environment template")
                    for line in value.splitlines():
                        line = line.strip()
                        if not line or line.startswith("#"):
                            continue
                        key, sep, default = line.partition("=")
                        if not sep or key in defaults:
                            raise Stop("Invalid environment template")
                        environment_line(key, default)
                        defaults[key] = default
            if template:
                for key in ("packages", "build_script", "entry", "args", "port", "health_path", "https_health", "credentials"):
                    base[key] = template[key]
                print("[PASS] Repository deployment template found")
            else:
                base.update(packages=ask("Package directories, comma separated", ".").split(","),
                            build_script=ask("Qualification/build npm script", "build"),
                            entry=ask("Built Node entry", "dist/main.js"),
                            args=ask("Application flags, space separated").split(),
                            port=int(ask("Loopback port", 3792)),
                            health_path=ask("Health path", "/healthz"),
                            https_health=confirm("Require HTTPS origin health"),
                            credentials=ask("Credential names, space separated").split())
            base = settings(base)
            print("\nReview application profile:\n" + json.dumps(base, indent=2))
            if not confirm("Register this profile"):
                raise Stop("Setup saved; profile not registered")
            self.data.update(profile=base, env_defaults=defaults)
            self.save()
        profile = self.data["profile"]
        with tempfile.TemporaryDirectory(prefix=".profile-", dir=CONFIG) as tmp:
            path = P(tmp) / "profile.json"
            atomic(path, json.dumps(profile))
            self.s.configure(path)
        return profile

    def editable(self, profile):
        if self.s.current.exists() or self.s.current.is_symlink():
            return False
        if not self.s.unit_path.exists() and not self.s.unit_path.is_symlink():
            return True
        # The existing release engine may leave a stopped unit after a failed initial publish.
        if not self.s.state_path.exists() or self.s.state_path.is_symlink():
            return False
        state = load(trusted(self.s.state_path, private=True))
        if state.get("phase") != "publish_failed" or state.get("published") is not None:
            return False
        self.s.initialize()
        self.s.installed_unit()
        active = run(["systemctl", "show", self.s.unit, "-p", "ActiveState", "--value"], capture=True)
        enabled = run(["systemctl", "show", self.s.unit, "-p", "UnitFileState", "--value"], capture=True)
        return active in ("inactive", "failed") and enabled == "disabled" and not self.s.listeners()

    def configure_inputs(self, profile):
        if not self.editable(profile):
            raise Stop("Initial setup inputs cannot be changed while a service is published or recovery is pending")
        directory(self.creds, 0o700)
        defaults = dict(self.data.get("env_defaults", {}))
        existing_env = self.env_path.exists() or self.env_path.is_symlink()
        if existing_env:
            seen = set()
            for line in private_text(self.env_path).splitlines():
                if not line:
                    continue
                key, sep, value = line.partition("=")
                if not sep or key in seen or environment_line(key, value) != line:
                    raise Stop("Unexpected managed environment")
                seen.add(key)
                defaults[key] = value
        if not existing_env or confirm("Edit existing non-secret environment"):
            values = {}
            print("\nNon-secret environment settings (credentials are entered separately).")
            for key, default in defaults.items():
                values[key] = ask(key, default)
                environment_line(key, values[key])
            while True:
                key = ask("Additional non-secret variable name; Enter to finish")
                if not key:
                    break
                if key in values:
                    raise Stop("Duplicate environment variable")
                values[key] = ask(key)
                environment_line(key, values[key])
            atomic(self.env_path, "\n".join(environment_line(k, v) for k, v in values.items()) + "\n")
        else:
            private_text(self.env_path)
            print("[PASS] Existing private environment retained")
        for name in profile["credentials"]:
            path = self.creds / name
            if path.exists() or path.is_symlink():
                private_text(path)
                if name == self.data.get("proxy_credential") or not confirm("Replace credential " + name):
                    print("[PASS] Existing credential retained:", name)
                    continue
            mode = choose("Credential " + name, ["Enter privately", "Generate random 256-bit hex"])
            if mode == "Generate random 256-bit hex":
                value = secrets.token_hex(32)
                # Record generation before writing; no secret goes into the draft.
                if name not in self.data["generated"]:
                    self.data["generated"].append(name)
                    self.save()
            else:
                if name in self.data["generated"]:
                    self.data["generated"].remove(name)
                    self.save()
                with warnings.catch_warnings():
                    warnings.simplefilter("error", getpass.GetPassWarning)
                    try:
                        value = getpass.getpass("Value for " + name + " (hidden): ")
                    except getpass.GetPassWarning as exc:
                        raise Stop("Cannot guarantee hidden terminal input") from exc
            if not value or len(value) > 4096 or any(ch in value for ch in "\0\r\n"):
                raise Stop("Invalid credential value")
            atomic(path, value + "\n")
            print("[PASS] Private credential saved:", name)
        print("[PASS] Configuration and credentials ready")

    def show_access(self):
        if not self.data.get("profile"):
            raise Stop("No profile")
        # Only generated access credentials, never a pasted token or the proxy key.
        names = [n for n in self.data["generated"] if n != "proxy-key" and n != self.data.get("proxy_credential")]
        name = choose("Generated credential to reveal", names)
        if confirm("Reveal once in this private terminal (do not share output)"):
            print(private_text(self.creds / name).strip())

    def validate_ols(self, stage, baseline=None):
        # Only this command has the documented warning-only exit-status exception.
        # Keep stdout and stderr for a private diagnostic, never echo raw config.
        result = subprocess.run([str(OLS / "bin/lshttpd"), "-t"], cwd="/",
                                stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                text=True, errors="replace", timeout=120, check=False)
        output = result.stdout + "\n" + result.stderr
        try:
            warnings = ols_validation_warnings(result.returncode, output)
            if baseline is not None and Counter(warnings) - Counter(baseline):
                raise Stop("New OpenLiteSpeed warnings compared with original configuration")
        except Stop as error:
            log = CONFIG / (".ols-" + self.site + "-" + stage + ".log")
            redacted = re.sub(r"(?i)[a-f0-9]{64}", "[REDACTED]", output)
            atomic(log, "Exit code: " + str(result.returncode) + "\n" + redacted[:65536])
            raise Stop(f"OLS {stage} validation: {error}; exit {result.returncode}; private log: {log}") from None
        print(f"[PASS] OLS {stage} validation: exit {result.returncode}, "
              f"{len(warnings)} recognized legacy warnings")
        return warnings

    def proxy_restore(self, receipt):
        path = admin_vhost(self.data["profile"]["domain"])
        if str(path) != receipt["path"] or digest(path) not in (receipt["original"], receipt["candidate"]):
            raise Stop("Virtual host changed concurrently; preserve it and inspect recovery")
        original = trusted(self.proxy_backup, private=True).read_bytes().decode()
        main = main_config()
        main_original = trusted(self.main_backup, private=True).read_bytes().decode()
        if (hashlib.sha256(original.encode()).hexdigest() != receipt["original"]
                or hashlib.sha256(main_original.encode()).hexdigest() != receipt["main_original"]
                or digest(main) not in (receipt["main_original"], receipt["main_candidate"])):
            raise Stop("Proxy backup mismatch or concurrent main configuration change; recovery held")
        atomic(path, original, receipt["mode"])
        os.chown(path, receipt["uid"], receipt["gid"])
        atomic(main, main_original, receipt["main_mode"])
        os.chown(main, receipt["main_uid"], receipt["main_gid"])
        self.validate_ols("restore", receipt.get("baseline_warnings"))
        run([OLS / "bin/lswsctrl", "restart"], capture=True)
        atomic(self.creds / receipt["credential"], secrets.token_hex(32) + "\n")
        receipt["phase"] = "restored"
        atomic(self.proxy_receipt, json.dumps(receipt, indent=2) + "\n")
        print("[PASS] Original virtual host restored; generated proxy key rotated")

    def proxy(self, profile):
        if has_php_gateway(self.site):
            raise Stop("PHP gateway receipt exists; do not apply OLS reverse proxy")
        if not profile["https_health"]:
            return
        if not self.editable(profile):
            raise Stop("Proxy setup is initial-only; stop and review existing deployment separately")
        previous = load(trusted(self.proxy_receipt, private=True)) if self.proxy_receipt.exists() else None
        if previous and previous.get("phase") == "switching":
            if confirm("Recover interrupted virtual host change"):
                self.proxy_restore(previous)
            else:
                raise Stop("Proxy recovery required")
            previous = None
        if previous and previous.get("phase") == "verified":
            self.s.c = profile
            if not confirm("Reconfigure verified proxy (restore original first)"):
                wizard_gate(self.s)
                print("[PASS] Existing verified proxy retained")
                return
            previous["phase"] = "switching"
            atomic(self.proxy_receipt, json.dumps(previous, indent=2) + "\n")
            self.proxy_restore(previous)
        domain = profile["domain"]
        path = blank_website(domain)
        original = path.read_bytes().decode()
        main = main_config()
        main_original = main.read_bytes().decode()
        main_candidate = vhost_throttle(main_original, domain)
        if not confirm("Use this dedicated CyberPanel site for the application; existing document root will not be served"):
            raise Stop("Proxy setup deferred")
        choices = [n for n in self.data["generated"] if n in profile["credentials"]]
        name = "proxy-key" if "proxy-key" in choices else choose("Generated 256-bit reverse proxy credential", choices)
        key_path = self.creds / name
        key = private_text(key_path).strip()
        if any(private_text(self.creds / other).strip() == key for other in profile["credentials"] if other != name):
            raise Stop("Proxy key must be independent of other credentials")
        header = ask("Private proxy header name", "X-CR-Proxy-Key")
        candidate = proxy_config(original, domain, profile["port"], header, key)
        self.data["proxy_credential"] = name
        self.save()
        if run(["ss", "-H", "-ltnp", "sport = :" + str(profile["port"])], capture=True):
            raise Stop("Application port already occupied")
        # First verify the existing certificate and origin; no insecure fallback.
        run(["curl", "--noproxy", "*", "--fail", "--silent", "--show-error",
             "--max-time", "10", "--resolve", domain + ":443:127.0.0.1",
             "--output", "/dev/null", "https://" + domain + "/"], capture=True)
        print("Target:", path, "| upstream: 127.0.0.1:" + str(profile["port"]))
        print("Will back up this VHost, disable its cache, redirect HTTP, apply private header and run a temporary probe.")
        print("Only this VHost and its main-config declaration (per-site throttle 20/10) are edited.")
        print("A graceful OpenLiteSpeed reload affects the server; other site blocks and global defaults are retained.")
        if not confirm("Apply and qualify proxy; on failure restore VHost and rotate generated proxy credential"):
            raise Stop("Proxy setup deferred")
        if admin_vhost(domain) != path or path.read_bytes().decode() != original or main.read_bytes().decode() != main_original:
            raise Stop("Virtual host changed; review again")
        baseline_warnings = self.validate_ols("baseline")
        if admin_vhost(domain) != path or path.read_bytes().decode() != original or main.read_bytes().decode() != main_original:
            raise Stop("Virtual host changed during baseline validation; review again")
        info = path.lstat()
        main_info = main.lstat()
        receipt = {"phase": "switching", "baseline_warnings": baseline_warnings, "path": str(path), "credential": name,
                   "main_original": hashlib.sha256(main_original.encode()).hexdigest(),
                   "main_candidate": hashlib.sha256(main_candidate.encode()).hexdigest(),
                   "main_mode": stat.S_IMODE(main_info.st_mode),
                   "main_uid": main_info.st_uid, "main_gid": main_info.st_gid,
                   "credential_digest": digest(key_path), "header": header,
                   "original": hashlib.sha256(original.encode()).hexdigest(),
                   "candidate": hashlib.sha256(candidate.encode()).hexdigest(),
                   "uid": info.st_uid, "gid": info.st_gid, "mode": stat.S_IMODE(info.st_mode)}
        atomic(self.proxy_backup, original)
        atomic(self.main_backup, main_original)
        atomic(self.proxy_receipt, json.dumps(receipt, indent=2) + "\n")
        try:
            atomic(path, candidate, 0o600)
            if digest(main) != receipt["main_original"]:
                raise Stop("Concurrent main configuration change")
            if main_candidate != main_original:
                atomic(main, main_candidate, receipt["main_mode"])
                os.chown(main, receipt["main_uid"], receipt["main_gid"])
            self.validate_ols("candidate", baseline_warnings)
            run([OLS / "bin/lswsctrl", "restart"], capture=True)
            self.qualify_proxy(profile, header, key, SENSITIVE_FILE_DENIAL_BLOCK in candidate)
            if digest(path) != receipt["candidate"] or digest(main) != receipt["main_candidate"]:
                raise Stop("Virtual host modified during qualification")
            private_proxy_copies(path, key)
        except (Stop, OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as error:
            detail = str(error) if isinstance(error, Stop) else type(error).__name__
            try:
                self.proxy_restore(receipt)
            except (Stop, OSError, subprocess.TimeoutExpired, KeyboardInterrupt) as recovery:
                recovery_detail = str(recovery) if isinstance(recovery, Stop) else type(recovery).__name__
                raise Stop(f"Proxy qualification failed ({detail}); recovery held ({recovery_detail})") from None
            raise Stop(f"Proxy qualification failed ({detail}); original restored; service was not published") from None
        receipt["phase"] = "verified"
        atomic(self.proxy_receipt, json.dumps(receipt, indent=2) + "\n")
        print("[PASS] HTTPS proxy, header replacement, HTTP redirect and no-cache probe")
        print("[PASS] Site-scoped throttle configured (effective external limits still require verification).")
        print("[NOTE] External ingress and browser/application security acceptance remain required before boot enable.")

    def qualify_proxy(self, profile, header, key, sensitive_denials=False):
        domain = profile["domain"]
        port = profile["port"]
        nonce = secrets.token_hex(16)
        # Do not handle external requests as root. Pass the credential via stdin, never argv/logs.
        command = ["sudo", "-u", profile["service_user"], "--", "/usr/bin/python3", "-B",
                   str(P(__file__).resolve()), "_probe", domain, str(port), header, nonce]
        proc = subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, start_new_session=True, cwd="/")
        try:
            proc.stdin.write(key + "\n")
            proc.stdin.close()
            if not select.select([proc.stdout], [], [], 10)[0] or proc.stdout.readline().strip() != "READY":
                raise Stop("Temporary proxy probe did not start")
            def probe(scheme, headers, path=None):
                number = 443 if scheme == "https" else 80
                return run(["curl", "--noproxy", "*", "--http1.1", "--silent", "--show-error",
                            "--max-time", "8", "--max-filesize", "65536", "--include", "--resolve", domain + ":" + str(number) + ":127.0.0.1",
                            *sum((["-H", h] for h in headers), []), scheme + "://" + domain + (path if path is not None else "/" + nonce)],
                           capture=True)
            spoof = [header + ": invalid", header + ": other", "X-Forwarded-Proto: http"]
            first = None
            for attempt in range(8):
                try:
                    response = probe("https", [])
                    if response.startswith("HTTP/1.1 200"):
                        first = response
                        break
                except Stop:
                    pass
                time.sleep(1)
            if first is None:
                raise Stop("HTTPS proxy unavailable")
            bodies = []
            for response in (first, probe("https", spoof), probe("https", [])):
                headers, sep, body = response.partition("\n\n")
                cache = re.findall(r"(?im)^cache-control:[ \t]*(.*)$", headers)
                if (not sep or not headers.startswith("HTTP/1.1 200") or
                        not cache or any(v.strip().lower() != "no-store" for v in cache) or
                        not match(re.escape(nonce) + r":[a-f0-9]{16}", body.strip()) or key in response):
                    raise Stop("Proxy header or no-cache probe failed")
                bodies.append(body.strip())
            if len(set(bodies)) != len(bodies):
                raise Stop("Proxy returned cached responses")
            response = probe("http", [header + ": invalid", "X-Forwarded-Proto: https"])
            if (not re.match(r"HTTP/1\.1 (301|302|307|308)\b", response)
                    or not re.search(r"(?im)^location:\s*https://" + re.escape(domain + "/" + nonce) + r"\s*$", response)
                    or key in response):
                raise Stop("Plain HTTP was not redirected before proxy")
            if sensitive_denials:
                qualify_sensitive_denials(probe, nonce, key)
                print("[PASS] CyberPanel sensitive-file denials (root and nested HTTPS paths)")
        finally:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(proc.pid, signal.SIGTERM)
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.wait()
        if run(["ss", "-H", "-ltnp", "sport = :" + str(port)], capture=True):
            raise Stop("Temporary probe listener has not stopped")

    def execute(self):
        if self.path.exists() or self.path.is_symlink():
            self.data = load(trusted(self.path, private=True))
            print("Resuming setup:", self.site)
        else:
            self.new()
        if has_php_gateway(self.site):
            self.s.initialize()
            wizard_gate(self.s)
            print("[PASS] Existing PHP gateway retained. Use service prepare/publish; no setup changes made.")
            return
        self.git_key()
        profile = self.profile()
        self.s.c = profile
        if not self.editable(profile):
            print("Service already published or in recovery. Use the normal release/lifecycle menu.")
            if confirm("Reveal a generated access credential"):
                self.show_access()
            return
        self.configure_inputs(profile)
        if profile["https_health"] and confirm("Configure and verify HTTPS reverse proxy"):
            self.proxy(profile)
        if confirm("Reveal a generated access credential in private terminal"):
            self.show_access()
        if confirm("Prepare approved Git commit (build and test only)"):
            self.s.execute("prepare", self.data["commit"])
        if confirm("Publish prepared release (start application, not enable boot)"):
            self.s.execute("publish", None)
            print("Before enabling at boot, verify application login/security and external HTTPS behavior.")
        print("Setup saved. Use the Application Services menu for status, health and enable.")


def qualify_sensitive_denials(probe, nonce, key):
    # Allow the preceding probes to leave the site-scoped rate-limit window.
    time.sleep(1.1)
    for path in sensitive_probe_paths(nonce):
        response = probe("https", [], path)
        if not re.match(r"HTTP/1\.1 403\b", response) or key in response:
            raise Stop("Sensitive-file denial probe failed")
        time.sleep(0.2)


def probe_main(args):
    """Disposable non-root backend, no business data, used only during proxy qualification."""
    from http.server import BaseHTTPRequestHandler, HTTPServer
    if os.geteuid() == 0 or len(args) != 4:
        raise Stop("Probe must run as non-root")
    domain, port, header, nonce = args
    port = int(port)
    key = sys.stdin.readline(256).strip()
    if (not domain_name(domain) or not 1024 <= port <= 65535 or
            not match(r"X-[A-Za-z0-9-]{1,50}", header) or not match(DIGEST, key)
            or not match(r"[a-f0-9]{32}", nonce)):
        raise Stop("Invalid probe")
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass
        def do_GET(self):
            values = self.headers.get_all(header) or []
            okay = (self.path == "/" + nonce and self.headers.get_all("Host") == [domain]
                    and self.headers.get_all("X-Forwarded-Proto") == ["https"]
                    and len(values) == 1 and hmac.compare_digest(values[0], key))
            body = (nonce + ":" + secrets.token_hex(8)).encode() if okay else b"rejected"
            # A forwarded sensitive path must NEVER masquerade as a web-server 403.
            if self.path in sensitive_probe_paths(nonce):
                self.send_response(418)
            else:
                self.send_response(200 if okay else 403)
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
    class Server(HTTPServer):
        def get_request(self):
            sock, address = super().get_request()
            sock.settimeout(2)
            return sock, address
    with Server(("127.0.0.1", port), Handler) as server:
        server.timeout = 1
        print("READY", flush=True)
        deadline = time.monotonic() + 100
        while time.monotonic() < deadline:
            server.handle_request()


def setup_wizard(target):
    if not sys.stdin.isatty():
        raise Stop("Setup Wizard requires a private interactive terminal")
    directory(CONFIG, 0o700)
    with (CONFIG / ".wizard.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Stop("Another setup wizard is active") from exc
        if not target:
            drafts = [p.stem.removeprefix(".setup-") for p in sorted(CONFIG.glob(".setup-*.json"))]
            if drafts:
                print("Saved setup IDs:", ", ".join(drafts))
            target = ask("Service ID (new or resume)")
        SetupWizard(target).execute()


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "_gateway-r3-probe":
        gateway_r3_probe(sys.argv[2:])
        return
    if len(sys.argv) > 1 and sys.argv[1] == "_probe":
        probe_main(sys.argv[2:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["list", "runtime-list", "runtime-install", "configure",
                        "wizard", "prepare", "publish", "rollback", "recover", "status", "health", "start", "stop",
                        "restart", "enable", "disable", "logs", "gateway-r3", "gateway-r3-restore", "passkeys-mode"])
    parser.add_argument("target", nargs="?")
    parser.add_argument("value", nargs="?")
    args = parser.parse_args()
    if os.geteuid() != 0:
        raise Stop("Root required")
    if args.action == "wizard":
        setup_wizard(args.target)
    elif args.action == "list":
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
    except (EOFError, KeyboardInterrupt):
        print("\n[INFO] Setup cancelled; saved state retained", file=sys.stderr)
        sys.exit(1)
    except (Stop, OSError, ValueError, KeyError, TypeError, subprocess.TimeoutExpired) as error:
        print("[FAIL]", str(error) if isinstance(error, Stop) else type(error).__name__, file=sys.stderr)
        sys.exit(1)
