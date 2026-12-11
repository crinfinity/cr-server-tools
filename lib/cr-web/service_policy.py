"""Validated data-only settings for isolated Node services."""
import re
from pathlib import PurePosixPath

from project import Stop

ID = r"[a-z0-9][a-z0-9-]{0,39}"
VERSION = r"v(22|24|26)\.[0-9]{1,4}\.[0-9]{1,4}"
SHA = r"[a-f0-9]{40}"
DIGEST = r"[a-f0-9]{64}"
DOMAIN = r"[a-z0-9](?:[a-z0-9.-]{0,251}[a-z0-9])?"
USER = r"[a-z_][a-z0-9_-]{0,30}"
SCRIPT = r"[a-zA-Z0-9][a-zA-Z0-9:_-]{0,63}"
REL = r"[a-zA-Z0-9_.-]+(?:/[a-zA-Z0-9_.-]+)*"


def match(pattern, value):
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def relative(value):
    return match(REL, value) and not any(p in (".", "..") for p in value.split("/"))


def settings(value):
    required = {"schema", "kind", "domain", "build_user", "service_user",
                "repository", "branch", "node_version", "packages",
                "build_script", "entry", "args", "port", "health_path",
                "https_health", "credentials"}
    if not isinstance(value, dict) or set(value) != required:
        raise Stop("Invalid service fields")
    c = value
    if type(c["schema"]) is not int or c["schema"] != 1 or c["kind"] != "node-service":
        raise Stop("Unsupported service schema")
    if not match(DOMAIN, c["domain"]) or "." not in c["domain"] or ".." in c["domain"]:
        raise Stop("Invalid domain")
    if not all(match(USER, c[k]) and c[k] != "root" for k in ("build_user", "service_user")) or c["build_user"] == c["service_user"]:
        raise Stop("Separate non-root build and service accounts required")
    if not match(r"git@github\.com:[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\.git", c["repository"]):
        raise Stop("Expected GitHub SSH repository")
    if not relative(c["branch"]) or c["branch"].startswith("-") or ".." in c["branch"]:
        raise Stop("Invalid branch")
    if not match(VERSION, c["node_version"]) or not relative(c["entry"]) or not c["entry"].endswith((".js", ".mjs", ".cjs")):
        raise Stop("Invalid runtime or entry")
    packages = c["packages"]
    if not isinstance(packages, list) or not packages or packages[0] != "." or len(packages) > 8 or not all(p == "." or relative(p) for p in packages) or len(set(packages)) != len(packages):
        raise Stop("Invalid package directories")
    if not match(SCRIPT, c["build_script"]):
        raise Stop("Invalid build script")
    if not isinstance(c["args"], list) or len(c["args"]) > 16 or not all(match(r"--[a-z][a-z0-9-]{0,63}", a) for a in c["args"]):
        raise Stop("Invalid application arguments")
    if type(c["port"]) is not int or not 1024 <= c["port"] <= 65535:
        raise Stop("Invalid port")
    if not match(r"/[A-Za-z0-9/_-]{0,127}", c["health_path"]) or type(c["https_health"]) is not bool:
        raise Stop("Invalid health configuration")
    names = c["credentials"]
    if not isinstance(names, list) or len(names) > 16 or not all(match(ID, n) for n in names) or len(set(names)) != len(names):
        raise Stop("Invalid credential names")
    return c


def unit_text(site, c, root, runtime, config):
    if not match(ID, site):
        raise Stop("Invalid service ID")
    current = root / "current"
    lines = [
        "[Unit]", "Description=CR Web Node service " + site,
        "Wants=network-online.target", "After=network-online.target",
        "StartLimitIntervalSec=300", "StartLimitBurst=5", "",
        "[Service]", "Type=simple", "User=" + c["service_user"],
        "WorkingDirectory=" + str(current), "Environment=NODE_ENV=production",
        "EnvironmentFile=" + str(config / (site + ".env")),
        "ExecStart=" + " ".join([str(runtime / "bin/node"), str(current / c["entry"]), *c["args"]]),
        "StateDirectory=cr-web-apps/" + site, "StateDirectoryMode=0700",
        "UMask=0077", "NoNewPrivileges=yes", "PrivateTmp=yes",
        "ProtectSystem=strict", "ProtectHome=yes", "ProtectKernelTunables=yes",
        "ProtectKernelModules=yes", "ProtectControlGroups=yes",
        "RestrictSUIDSGID=yes", "Restart=on-failure", "RestartSec=15s",
        "TimeoutStopSec=120s", "StandardOutput=journal", "StandardError=journal",
    ]
    for name in c["credentials"]:
        lines.append("LoadCredential=" + name + ":" + str(config / (site + ".credentials") / name))
    return "\n".join(lines + ["", "[Install]", "WantedBy=multi-user.target", ""])


def runtime_package(version, machine):
    if not match(VERSION, version) or machine not in ("aarch64", "x86_64"):
        raise Stop("Unsupported runtime")
    arch = {"aarch64": "arm64", "x86_64": "x64"}[machine]
    return "node-" + version + "-linux-" + arch


def archive_member(name, prefix):
    p = PurePosixPath(name)
    if p.is_absolute() or not p.parts or p.parts[0] != prefix or ".." in p.parts:
        raise Stop("Unsafe runtime archive path")
    return p
