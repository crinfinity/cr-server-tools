# CR Server Tools

Reusable server-side deployment and website management tools for CR Infinity infrastructure.

Release candidate: **1.2.6** (R2/R3 PHP Gateway compatibility for the CR Notification Bridge Passkeys release; offline qualification and deployment approval required). The retained R2 81/81 Oracle evidence is historical; actual R3 runtime, exact installed release and Passkey device acceptance remain pending. See [Node setup and deployment contract](docs-workflow-1.2.1.md#125--bridge-r3-final-integration).

The primary command is:

    cr-web

`cr-web` standardizes website deployment workflows across multiple Linux VPS providers while keeping website-specific configuration separate from the reusable tool.


## Goals

CR Server Tools provides a consistent workflow for:

- managing multiple websites on one server;
- validating server and website deployment environments;
- checking Git repositories and deploy-key access;
- safely fetching and pulling source code;
- validating Node.js and npm versions;
- installing frontend dependencies;
- running production frontend builds;
- verifying build output;
- performing guarded deployments;
- creating and managing per-site CR Web configuration;
- updating CR Server Tools itself.


## Supported Platform

CR Server Tools v1 is designed primarily for:

- Ubuntu;
- Debian;
- CyberPanel / OpenLiteSpeed environments;
- Git repositories accessed over SSH;
- GitHub deploy keys;
- Node.js projects;
- npm projects;
- Vite-based frontend builds.

The architecture itself is VPS-provider independent and can be used with infrastructure such as:

- Oracle Cloud;
- Contabo;
- AWS;
- Vultr;
- Hetzner;
- similar Linux VPS providers.

Automatic base-package installation currently supports `apt`-based distributions.

Automatic frontend package-manager support in v1 is limited to:

    npm


## Repository Structure

    cr-server-tools/
    ├── VERSION
    ├── install.sh
    ├── bin/
    │   └── cr-web
    ├── lib/
    │   └── cr-web/
    │       ├── common.sh
    │       ├── site.sh
    │       ├── git.sh
    │       ├── node.sh
    │       ├── deploy.sh
    │       ├── wizard.sh
    │       └── update.sh
    ├── templates/
    │   └── site.conf.example
    └── README.md


## Installed Server Layout

After installation:

    /usr/local/sbin/cr-web

    /usr/local/lib/cr-web/
    ├── common.sh
    ├── site.sh
    ├── git.sh
    ├── node.sh
    ├── deploy.sh
    ├── wizard.sh
    └── update.sh

    /usr/local/share/cr-server-tools/
    ├── VERSION
    └── templates/
        └── site.conf.example

    /etc/cr-web/
    └── sites.d/
        └── <site-id>.conf


## Separation of Responsibilities

CR Server Tools separates three concerns.

### Source repository

The repository contains reusable CR Server Tools code only.

It does not contain website credentials or server-specific private keys.

### Server installation

Reusable executable code is installed under:

    /usr/local/sbin
    /usr/local/lib
    /usr/local/share

### Website configuration

Website-specific configuration is stored separately under:

    /etc/cr-web/sites.d

Deploy keys remain under the website Linux user's home directory.


## Security Model

The CR Server Tools repository must never contain:

- private SSH keys;
- website passwords;
- database credentials;
- API secrets;
- production environment secrets.

Repository deploy keys remain on the target server.

The default deploy-key location is:

    <WEB_USER_HOME>/.ssh/<SITE_ID>_deploy

Site configuration may contain the deploy-key path, but never the private-key content.

Git, npm and frontend build operations are executed as the configured website Linux user whenever practical.

Administrative operations such as:

- installing CR Server Tools;
- writing configuration under `/etc`;
- installing server runtimes;
- updating CR Server Tools;

require root privileges.


## Website Configuration

Each managed website has its own configuration file:

    /etc/cr-web/sites.d/<site-id>.conf

Example:

    SITE_CONFIG_VERSION="1"

    SITE_ID="example-site"
    NAME="Example Website"
    DOMAIN="example.com"
    WEB_USER="exampleuser"

    SITE_ROOT="/home/example.com/public_html"
    REPO_DIR="/home/example.com/public_html/wp-content/themes/example-theme"

    GIT_REMOTE="origin"
    GIT_BRANCH="main"
    GIT_REMOTE_URL="git@github.com:example/example-repo.git"
    GIT_HOST="github.com"
    GIT_SSH_USER="git"

    DEPLOY_KEY=""

    NODE_MAJOR="22"
    NPM_MAJOR="10"

    PACKAGE_MANAGER="npm"
    INSTALL_COMMAND="npm ci"
    BUILD_COMMAND="npm run build"

    BUILD_DIR="assets/dist"
    BUILD_MARKER="assets/dist/.vite/manifest.json"

Normally, site configuration should be created through:

    sudo cr-web add

rather than written manually.

The canonical documented example is:

    templates/site.conf.example


## Website Configuration Fields

### Identity

`SITE_ID`

Stable internal identifier.

Allowed characters:

- lowercase letters;
- numbers;
- dot;
- underscore;
- hyphen.

Example:

    ohoka-demo

`NAME`

Human-readable website name displayed in CR Web Manager.

`DOMAIN`

Primary hostname associated with the website.

`WEB_USER`

Linux user that owns and deploys the website.


### Paths

`SITE_ROOT`

Website document root.

Example:

    /home/example.com/public_html

`REPO_DIR`

Directory containing the Git repository.

For a WordPress theme repository this may be:

    /home/example.com/public_html/wp-content/themes/cr-core


### Git

`GIT_REMOTE`

Default:

    origin

`GIT_BRANCH`

Default:

    main

`GIT_REMOTE_URL`

Optional expected remote URL used for verification.

`GIT_HOST`

Default:

    github.com

`GIT_SSH_USER`

Default:

    git


### Deploy Key

`DEPLOY_KEY`

Optional explicit private-key path.

When blank, CR Web Manager derives:

    <WEB_USER_HOME>/.ssh/<SITE_ID>_deploy


### Node.js and npm

`NODE_MAJOR`

Required Node.js major version.

Default:

    22

`NPM_MAJOR`

Required npm major version.

Default:

    10


### Frontend

`PACKAGE_MANAGER`

CR Server Tools v1 currently supports:

    npm

`INSTALL_COMMAND`

Default:

    npm ci

`BUILD_COMMAND`

Default:

    npm run build

`BUILD_DIR`

Build output directory relative to `REPO_DIR`.

Example:

    assets/dist

`BUILD_MARKER`

Optional file used to verify that the build completed successfully.

For Vite:

    assets/dist/.vite/manifest.json


## Safe Git Policy

CR Server Tools does not automatically repair or overwrite unsafe repository state.

Before deployment it checks:

- website Linux user exists;
- repository directory exists;
- directory is a valid Git working tree;
- expected branch is checked out;
- expected remote exists;
- optional expected remote URL matches;
- working tree is clean;
- deploy key exists;
- deploy key ownership is correct;
- deploy key permissions are safe;
- Git SSH authentication succeeds.

Remote state is refreshed using:

    git fetch

Local and remote history are compared using:

    git rev-list --left-right --count HEAD...origin/main

Deployment is aborted when:

- local uncommitted changes exist;
- the server contains local commits not present on remote;
- local and remote histories have diverged.

When remote commits can be applied safely, CR Server Tools uses:

    git pull --ff-only

CR Server Tools does not automatically use destructive Git operations such as:

    git reset --hard
    git clean -fd
    git checkout --force

It also does not automatically:

    git push
    git pull --rebase

Production servers are treated as deployment targets, not development workstations.


## Frontend Deployment Policy

The default npm deployment workflow is:

    precheck
        ↓
    git fetch
        ↓
    compare local and remote
        ↓
    git pull --ff-only
        ↓
    npm ci
        ↓
    npm run build
        ↓
    verify build output
        ↓
    verify final Git state
        ↓
    deploy success

Any failed guard aborts the deployment.


## Node.js Policy

The configured Node.js and npm major versions are validated before deployment.

Example:

    NODE_MAJOR="22"
    NPM_MAJOR="10"

When Node.js is missing on a supported apt-based system, CR Web Manager can install the configured Node.js major using NodeSource.

If Node.js is already installed with a different major version, automatic replacement is refused.

This prevents CR Server Tools from silently changing a runtime that may already be required by other applications on the server.

npm can be aligned to the configured major version when the Node.js runtime is otherwise valid.


## Dependency Installation

For npm projects the recommended command is:

    npm ci

This requires:

    package.json
    package-lock.json

`npm ci` is preferred for deployment because it provides a deterministic install based on the lock file.


## Build Verification

A build may be configured as:

    BUILD_COMMAND="npm run build"
    BUILD_DIR="assets/dist"
    BUILD_MARKER="assets/dist/.vite/manifest.json"

After the build, CR Web Manager checks:

- build directory exists;
- build directory contains files;
- build directory ownership;
- optional build marker exists;
- build directory is Git-ignored when detectable.

The final Git working tree is checked again after deployment.


## Deploy Precheck

Deploy precheck validates the environment without changing the Git revision or rebuilding the project.

Checks include:

- required server commands;
- website user;
- site paths;
- repository ownership;
- Git repository;
- branch;
- remote;
- working tree;
- deploy key;
- Git SSH authentication;
- Node.js;
- npm;
- frontend project files.


## Full Diagnostics

Full diagnostics performs broader validation.

It may perform a safe:

    git fetch

to compare the current server revision with the configured remote.

Diagnostics does not perform:

    git pull
    npm ci
    npm run build

unless the user explicitly selects those operations separately.


## Repository Deploy Keys

CR Web Manager can create an ED25519 deploy key for a website.

The private key remains on the server.

The public key is displayed so it can be registered with the Git repository.

For GitHub:

    Repository
      → Settings
      → Deploy keys
      → Add deploy key

For production pull-only deployments:

    Allow write access

should remain disabled.

After the key has been added to the repository, CR Web Manager can test SSH authentication.


## Interactive CR Web Manager

Start:

    sudo cr-web

The main menu lists website configurations found in:

    /etc/cr-web/sites.d


## Main Menu

The main menu contains:

    Websites
    ├── <configured website>
    ├── <configured website>
    ├── ...
    ├── Add Website
    └── Update CR Server Tools


## Website Menu

Each website provides the following groups.

### Overview / Diagnostics

- Website information
- Deploy precheck
- Full deploy diagnostics

### Git

- Git status
- Git / repository access check
- Fetch + compare origin
- Safe pull

### Node / Frontend

- Node / npm / Vite check
- Install / align Node runtime
- Install dependencies
- Build frontend
- Check build output

### Repository Deploy Key

- Deploy key check
- Setup / verify deploy key

### Deploy

- Deploy latest

### Configuration

- Edit website config
- Remove website config


## Add Website Wizard

Run:

    sudo cr-web add

The wizard collects:

- website name;
- site ID;
- domain;
- Linux website user;
- document root;
- repository path;
- Git remote;
- Git branch;
- expected repository URL;
- Git SSH host;
- Git SSH user;
- Node.js major;
- npm major;
- package manager;
- dependency install command;
- build command;
- build directory;
- optional build marker.

The generated configuration is stored under:

    /etc/cr-web/sites.d/<site-id>.conf

Generated configuration is validated before the website setup is considered complete.


## Editing Website Configuration

Existing website configuration can be edited through the website menu.

The updated configuration is validated before being accepted.


## Removing Website Configuration

Removing a website from CR Web Manager removes only:

    /etc/cr-web/sites.d/<site-id>.conf

It does not delete:

- website files;
- Git repository;
- deploy keys;
- databases.


## Installation

### Local Repository Installation

From a checked-out repository:

    sudo bash install.sh

The installer automatically detects that it is running from a complete local source tree.

An explicit source root can also be supplied:

    sudo env \
        CR_SERVER_TOOLS_SOURCE_ROOT=/path/to/cr-server-tools \
        bash /path/to/cr-server-tools/install.sh


## Remote Installation

After the repository is published, `install.sh` also supports remote source installation.

Default repository:

    crinfinity/cr-server-tools

Default channel:

    main

These can be overridden with:

    CR_SERVER_TOOLS_REPO="owner/repository"
    CR_SERVER_TOOLS_CHANNEL="main"

The raw GitHub source URL is constructed automatically from those values.


## Installer Behavior

`install.sh`:

1. requires root;
2. detects the Linux distribution;
3. checks required server tools;
4. installs missing base dependencies on supported apt systems;
5. selects local or remote source;
6. validates all release files;
7. runs Bash syntax validation;
8. backs up an existing CR Server Tools installation;
9. installs the new release under `/usr/local`;
10. creates required configuration directories;
11. preserves existing site configuration;
12. performs post-install validation.

The installer does not modify:

- website source code;
- website databases;
- deploy keys;
- existing site configuration contents.


## Installed Configuration Directory

CR Web Manager uses:

    /etc/cr-web

Website configs live under:

    /etc/cr-web/sites.d


## Installed Tool Paths

Executable:

    /usr/local/sbin/cr-web

Modules:

    /usr/local/lib/cr-web

Version and shared files:

    /usr/local/share/cr-server-tools


## Self Update

**1.1.x → 1.2.0:** the old updater cannot fetch the new modules. Use the reviewed pinned full checkout installer after qualification; see [1.2 workflow](docs-workflow-1.2.md). Subsequent 1.2 updates include the new manifest.

Run:

    sudo cr-web update

The updater compares:

    installed VERSION
        vs
    remote VERSION

When a newer version exists, update flow is:

    download release
        ↓
    validate downloaded files
        ↓
    bash syntax validation
        ↓
    backup current installation
        ↓
    install new release
        ↓
    validate installed executable

Previous tool installations are backed up under:

    /var/backups/cr-server-tools/

Self update does not modify:

    /etc/cr-web/sites.d

and does not modify website deploy keys.

Automatic downgrade is refused.


## Versioning

The canonical project version is stored in:

    VERSION

Current version:

    1.2.1

Version changes should follow semantic versioning where practical:

    MAJOR.MINOR.PATCH


## CLI

Interactive manager:

    sudo cr-web

Version:

    cr-web --version

Help:

    cr-web --help

Add website:

    sudo cr-web add

Update CR Server Tools:

    sudo cr-web update


## Development Validation

Validate all Bash source files before committing:

    for file in \
        install.sh \
        bin/cr-web \
        lib/cr-web/*.sh
    do
        bash -n "$file" || exit 1
        echo "[PASS] $file"
    done

Validate the example website configuration:

    bash -c '
    source lib/cr-web/common.sh
    source lib/cr-web/site.sh

    cr_web_site_load templates/site.conf.example || exit 1
    cr_web_site_print_info
    '


## Design Principles

CR Server Tools follows these safety principles:

- no destructive Git recovery automatically;
- no automatic overwrite of local repository changes;
- no automatic Git push;
- no private deploy keys in source control;
- no website-specific paths hardcoded into reusable modules;
- no unnecessary Node.js replacement;
- deployment commands run as the website owner where appropriate;
- website configuration remains separate under `/etc/cr-web`;
- updates do not alter website configs or credentials;
- production servers are treated as deployment targets.


## Project Status

Version `1.1.2` includes guided WordPress/Composer/Vite releases, a framed website dashboard, per-site ServiceControl schedules, and bootstrap support for application CLIs inside private symlink releases. Existing deploy-key selection and the legacy commands remain available.

Deployment to each new website still requires:

- static Bash syntax audit;
- cross-module logic audit;
- deployment exit-code audit;
- filesystem/permission audit;
- installer/update consistency audit;
- Linux integration testing;
- controlled deployment testing against a real website.


## License

Private/internal CR Infinity infrastructure tooling unless otherwise specified.

## 1.1 project workflow

See [docs-workflow-1.1.md](docs-workflow-1.1.md) and [CHANGELOG.md](CHANGELOG.md).
The original commands above remain available. `cr-web` now opens the website dashboard; select **Advanced tools** for the previous operations. The new WordPress release workflow is explicitly configured per site.

## 1.2 Node service workflow

See [docs-workflow-1.2.md](docs-workflow-1.2.md) for isolated Node versions, dedicated users, private release receipts, guarded publish/rollback, systemd health and manual HTTPS proxy qualification. Existing WordPress workflows are unchanged. The `cr-web service` commands and Application Services menu are opt-in. See [1.2.0 acceptance evidence](docs-acceptance-1.2.0.md) for the completed Oracle tool upgrade; first actual Node application deployment remains pending.

## 1.2.3 OpenLiteSpeed runtime validation hotfix

Recognizes only the four observed legacy OLS warnings, checks original configuration before changes and rejects new or unknown diagnostics even on exit 0. Resume interrupted v1.2.2 proxy recovery through the existing Wizard; all actual proxy probes and reload gates remain mandatory.

## 1.2.2 CyberPanel compatibility hotfix

Recognizes the exact observed CyberPanel sensitive-file denial block and retains it before the generated HTTPS redirect. Unknown custom rewrites remain blocked. Resume existing unpublished setup by its original ID after the pinned update; retain existing environment and credentials. Actual OLS proxy qualification remains required.

## 1.2.1 Node Service Setup Wizard

Use the guided [s] Add / resume Node service menu after accepted upgrade. See [docs-workflow-1.2.1.md](docs-workflow-1.2.1.md). It reuses the installed runtime and release engine, provisions isolated accounts and deploy key, imports the pinned repo profile, prompts privately for credentials and applies/qualifies supported site-scoped OLS proxy configuration with backup/recovery. Offline qualification: `sudo bash tests/qualify.sh`. See [1.2.1 acceptance evidence](docs-acceptance-1.2.1.md). Synchronize Windows to the promoted revision before a pinned tool update; actual Wizard/HTTPS application acceptance remains separate.
