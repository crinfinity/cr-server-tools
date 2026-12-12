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


# Wizard values are data, never shell code or unrestricted systemd environment.
def domain_name(value):
    return (isinstance(value, str) and 1 < len(value) <= 253 and "." in value
            and all(match(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                    for label in value.split(".")))


def environment_line(key, value):
    blocked = ("LD_", "DYLD_", "PYTHON", "GIT_", "SYSTEMD_", "LISTEN_", "NPM_CONFIG_", "NODE_")
    if (not match(r"[A-Z][A-Z0-9_]{0,79}", key) or key.startswith(blocked)
            or key in {"PATH", "HOME", "USER", "LOGNAME", "SHELL", "ENV", "BASH_ENV",
                       "STATE_DIRECTORY", "CREDENTIALS_DIRECTORY", "TMPDIR", "XDG_RUNTIME_DIR"}
            or not match(r"[A-Za-z0-9_./:@,+%=-]{0,1024}", value)
            or key.endswith(("_TOKEN", "_SECRET", "_PASSWORD", "_KEY"))):
        raise Stop("Unsafe or secret environment value; use credential files")
    return key + "=" + value


def vhost_block(text, domain):
    if not domain_name(domain):
        raise Stop("Invalid website domain")
    pattern = (r"(?im)^[ \t]*virtualhost[ \t]+" + re.escape(domain)
               + r"[ \t]*\{[ \t]*\r?\n([^{}]*?)^[ \t]*\}[ \t]*$")
    blocks = list(re.finditer(pattern, text))
    if len(blocks) != 1:
        raise Stop("Unsupported or ambiguous virtual host mapping")
    return blocks[0]


def vhost_mapping(text, domain):
    block = vhost_block(text, domain)
    paths = re.findall(r"(?im)^[ \t]*configFile[ \t]+(\S+)[ \t]*$", block.group(1))
    expected = "/usr/local/lsws/conf/vhosts/" + domain + "/vhost.conf"
    if len(paths) != 1:
        raise Stop("Virtual host config path missing")
    path = paths[0].replace("$SERVER_ROOT", "/usr/local/lsws").replace("$VH_NAME", domain)
    if path.startswith("conf/"):
        path = "/usr/local/lsws/" + path
    if path != expected:
        raise Stop("Only standard CyberPanel vhost.conf is supported")
    return expected


def vhost_throttle(text, domain):
    """OLS reads these fields from the selected virtualHost, not global defaults."""
    vhost_mapping(text, domain)
    block = vhost_block(text, domain)
    body = block.group(1)
    for key, limit in (("staticReqPerSec", 20), ("dynReqPerSec", 10)):
        pattern = r"(?im)^[ \t]*" + key + r"[ \t]+([0-9]+)[ \t]*$"
        values = list(re.finditer(pattern, body))
        if len(values) > 1 or (not values and re.search(r"(?im)^[ \t]*" + key + r"\b", body)):
            raise Stop("Ambiguous existing per-site throttle")
        if values:
            current = int(values[0].group(1))
            if current > limit:
                raise Stop("Existing site throttle needs operator review")
            if current == 0:
                body = re.sub(pattern, "  " + key + " " + str(limit), body)
        else:
            body += "  " + key + " " + str(limit) + "\n"
    return text[:block.start(1)] + body + text[block.end(1):]


def top_blocks(value):
    """Simple OLS blocks with nested contexts and heredocs."""
    result = []
    stack = []
    heredoc = None
    offset = 0
    for line in value.splitlines(keepends=True):
        stripped = line.strip()
        if heredoc:
            if stripped == heredoc:
                heredoc = None
        elif stripped and not stripped.startswith("#"):
            marker = re.search(r"<<<([A-Za-z0-9_]+)$", stripped)
            if marker:
                heredoc = marker.group(1)
            elif stripped.endswith("{"):
                stack.append((stripped[:-1].strip(), offset, offset + len(line)))
            elif stripped == "}":
                if not stack:
                    raise Stop("Unbalanced virtual host configuration")
                name, begin, body = stack.pop()
                if not stack:
                    result.append((name, begin, offset + len(line), value[body:offset]))
            elif stripped.endswith("}"):
                raise Stop("Unsupported inline virtual host block")
        offset += len(line)
    if stack or heredoc:
        raise Stop("Unbalanced virtual host configuration")
    return result


SENSITIVE_FILE_DENIALS = (
    "# BEGIN CyberPanel sensitive-file denials",
    r"RewriteRule (^|/)\.env - [F,L]",
    r"RewriteRule (^|/)\.git(/|$) - [F,L]",
    r"RewriteRule (^|/)\.htpasswd$ - [F,L]",
    r"RewriteRule (^|/)\.user\.ini$ - [F,L]",
    r"RewriteRule (^|/)\.htaccess$ - [F,L]",
    "# END CyberPanel sensitive-file denials",
)
SENSITIVE_FILE_DENIAL_BLOCK = "\n".join(SENSITIVE_FILE_DENIALS)


# Narrow compatibility for owner-observed OLS 1.9.3 diagnostics only.
# Do not accept arbitrary WARN messages or rely on exit status alone.
OLS_KNOWN_WARNINGS = {
    "autossl": r"\[PlainConf\] \[httpServerConfig:\] Not support \[autossl 1\] in file /usr/local/lsws/conf/httpd_config\.conf:\d+",
    "acmeemail": r"\[PlainConf\] \[httpServerConfig:\] Not support \[acmeemail admin@cyberpanel\.net\] in file /usr/local/lsws/conf/httpd_config\.conf:\d+",
    "example-uid": r"\[\d+\] \[config:server:vhosts:vhost:Example\] Uid of /usr/local/lsws/Example/html/ is 0, smaller than minimum requirement 11, use server uid!",
    "example-gid": r"\[\d+\] \[config:server:vhosts:vhost:Example\] Gid of /usr/local/lsws/Example/html/ is 65534, smaller than minimum requirement 10, use server gid!",
}


def ols_validation_warnings(returncode, output):
    """Return known warning identifiers; any other diagnostic fails closed."""
    if returncode not in (0, 1):
        raise Stop("Unexpected OpenLiteSpeed validation exit status")
    warnings = []
    prefix = r"(?:\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}\.\d+\s+)?\[WARN\]\s+"
    for line in output.splitlines():
        if not line.strip():
            continue
        known = next((name for name, pattern in OLS_KNOWN_WARNINGS.items()
                      if re.fullmatch(prefix + pattern, line.strip())), None)
        if known is None:
            raise Stop("Unexpected OpenLiteSpeed validation diagnostic")
        warnings.append(known)
    if returncode == 1 and not warnings:
        raise Stop("OpenLiteSpeed validation failed without recognized diagnostics")
    return sorted(warnings)


def sensitive_probe_paths(nonce):
    names = (".env", ".git/config", ".htpasswd", ".user.ini", ".htaccess")
    return tuple(prefix + name for prefix in ("/", "/" + nonce + "/") for name in names)


def retained_sensitive_denials(content):
    """Accept only simple directives and the exact observed CyberPanel security block."""
    lines = [line.strip() for line in content.splitlines() if line.strip()]
    found = False
    index = 0
    while index < len(lines):
        line = lines[index]
        if line.startswith("#") or match(r"(?:enable|autoLoadHtaccess|logLevel)\s+\d+", line):
            index += 1
            continue
        marker = re.fullmatch(r"rules\s+<<<([A-Za-z0-9_]+)", line)
        end = index + len(SENSITIVE_FILE_DENIALS) + 1
        if (not found and marker and end < len(lines)
                and tuple(lines[index + 1:end]) == SENSITIVE_FILE_DENIALS
                and lines[end] == marker.group(1)):
            found = True
            index = end + 1
            continue
        raise Stop("Existing custom rewrite rules; no automatic overwrite")
    return found


def proxy_config(original, domain, port, header, secret):
    """Conservative patch for a new dedicated CyberPanel website only."""
    if (not domain_name(domain) or type(port) is not int or not 1024 <= port <= 65535
            or not match(r"X-[A-Za-z0-9-]{1,50}", header)
            or header.lower() in {"x-forwarded-proto", "x-forwarded-for", "x-cr-console"}
            or not match(DIGEST, secret)):
        raise Stop("Invalid proxy configuration")
    if ("CR-WEB NODE PROXY" in original or "\x00" in original or len(original) > 65536
            or re.search(r"(?im)^\s*(include|extraHeaders|perClientConnLimit)\b", original)
            or re.search(r"(?im)^\s*(type\s+proxy|extprocessor\s+crweb_node)\b", original)):
        raise Stop("Existing custom proxy/header/include configuration; no automatic overwrite")
    blocks = top_blocks(original)
    remove = []
    seen = set()
    acme = False
    sensitive_denials = False
    for name, begin, end, content in blocks:
        key = " ".join(name.lower().split())
        if key.startswith("context "):
            if key.split(" ", 1)[1].rstrip("/") != "/.well-known/acme-challenge" or acme:
                raise Stop("Existing non-ACME or duplicate context; no automatic overwrite")
            acme = True
        if key in ("rewrite", "module cache"):
            if key in seen:
                raise Stop("Duplicate virtual host block")
            seen.add(key)
            if key == "rewrite":
                sensitive_denials = retained_sensitive_denials(content)
            remove.append((begin, end))
    body = original
    for begin, end in reversed(remove):
        body = body[:begin] + body[end:]
    if not acme:
        raise Stop("Expected existing CyberPanel ACME context; do not replace renewal path")
    denials = SENSITIVE_FILE_DENIAL_BLOCK + "\n" if sensitive_denials else ""
    return body.rstrip() + "\n\n" + f"""# BEGIN CR-WEB NODE PROXY
rewrite {{
  enable 1
  autoLoadHtaccess 0
  rules <<<CRWEB_RULES
{denials}RewriteCond %{{HTTPS}} !=on
RewriteCond %{{REQUEST_URI}} !^/\\.well-known/acme-challenge/
RewriteRule ^ https://{domain}%{{REQUEST_URI}} [R=301,L]
CRWEB_RULES
}}
module cache {{
  enableCache 0
  enablePrivateCache 0
  checkPublicCache 0
  checkPrivateCache 0
}}
extprocessor crweb_node {{
  type proxy
  address 127.0.0.1:{port}
  maxConns 50
  initTimeout 30
  retryTimeout 0
  respBuffer 0
}}
context / {{
  type proxy
  handler crweb_node
  addDefaultCharset off
  extraHeaders <<<CRWEB_HEADERS
RequestHeader unset {header}
RequestHeader set {header} "{secret}"
RequestHeader unset X-Forwarded-Proto
RequestHeader set X-Forwarded-Proto "https"
Header set Cache-Control "no-store"
CRWEB_HEADERS
}}
# END CR-WEB NODE PROXY
"""
