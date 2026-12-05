# DOMjudge deployment and versions

Prepared on 2026-11-03 from the [AUT reference Compose setup](https://github.com/aut-icpc/containerized-DOMjudge)
and [official image documentation](https://github.com/DOMjudge/domjudge-packaging/tree/main/docker).
The [official download page](https://www.domjudge.org/download) lists **9.0.1**, released
2026-06-11, as the latest stable release. Both services use that release.

## Placement and settings

The server play runs before the worker play. acm1 serves HTTP on
`198.18.130.11:80`; MariaDB has no host port. acm2, acm3 and acm4 each run two
privileged judgehost containers with the host cgroup namespace and a writable
`/sys/fs/cgroup` bind mount, as required by the official image. They connect to
acm1 over the private VM network; no inbound judgehost port is needed.

The inspected VMs run Ubuntu 24.04 AMD64, kernels 6.8, four vCPUs and cgroup v2.
The role checks the platform, cgroup controllers, kernel and unused submission
UID before starting workers. Daemon IDs 1 and 2 pin work to CPUs 1 and 2.
These are virtual CPUs; consistent contest timings also depend on hypervisor
CPU allocation. Test all contest languages and sample submissions before use.

Settings live in `inventory/group_vars/domjudge.yml`; reusable defaults are in
`roles/domjudge/defaults/main.yml`. The Compose directory is
`/opt/domjudge-compose` and the project name is `acm-domjudge` on every VM.
Container names remain Compose-managed. Worker identities are
`vm-acm2-judge-1`, `vm-acm2-judge-2`, and the corresponding acm3/acm4 names.
No worker volume masks the image's judgehost code or shares per-worker state.

The database and DOMserver `etc` directory use separate named volumes,
`acm-domjudge_mariadb_data` and `acm-domjudge_domserver_etc`. All containers
use `restart: unless-stopped`, health checks and bounded Docker logs.
The apply waits for healthy containers, checks the public API and verifies each
worker's authenticated registration. Restart policies handle VM reboot.

HTTP is the configured private-network endpoint. For a public domain, configure
TLS through a reverse proxy and set `domjudge_base_url` to its HTTPS URL with
a trailing slash, without appending `api`. Bind published Docker ports with
`domjudge_listen_address`; Docker-published ports can bypass UFW rules.

## Image and compiler versions

All three image references include a tag and digest in inventory. Docker Hub
metadata confirmed these tags on 2026-11-03. The DOMjudge tag images were rebuilt
on 2026-10-30; digest pinning keeps compiler packages identical across workers.
MariaDB uses the 10.11 maintenance line, pinned to the resolved image digest.
Change both tag and digest together when deliberately upgrading.

Compiler binaries and compile scripts have different version identities:

* Compile scripts are the wrappers shipped in DOMjudge **9.0.1**, source commit
  `90bbb727906efb438ac2ec7512c09f17824cfc41`. They do not have independent semantic
  versions. The baseline source hashes below identify their exact content.
* Compiler/runtime versions come from the **submission chroot**, not the VM or
  outer container. They depend on the image build. Exact package and binary
  versions are captured during deployment rather than inferred from Ubuntu's
  package defaults.

The stock wrappers use GCC for C, G++ for C++, `javac`/Java for Java, and **PyPy3**
for Python 3. The C and C++ wrappers use `-Wall -O2 -static -pipe`; the stock
C++ wrapper does not explicitly set `-std`, so the compiler's default applies.
The image does not supply every language for which DOMjudge ships a wrapper;
only enable languages after confirming their toolchain in the chroot.

### Baseline compile-script source hashes

Source: [DOMjudge 9.0.1](https://github.com/DOMjudge/domjudge/tree/9.0.1/sql/files/defaultdata).
These identify the unmodified release scripts. The active database report below
is authoritative after a jury edits an executable in the web UI.

| Release script | SHA-256 |
| --- | --- |
| `judge/compile.sh` | `532671df2f920ed3cd15614919162ed80fdfef713aa97777cb8e03fe5a6899fb` |
| `sql/files/defaultdata/c/run` | `b70ba1aa3f1a857179c53f48bb1d3ce385a5017dc489182f6ab245c0bcc8ba16` |
| `sql/files/defaultdata/cpp/run` | `360e29556f2e544de22ac24b7db408584ebe9ff0c8ad55efa22dd7558df4c6cb` |
| `sql/files/defaultdata/java_javac/run` | `30154689edf06de1283c2f75f4df7a30fca9a30fb6ae25eb254a66f0cbadaf54` |
| `sql/files/defaultdata/java_javac_detect/run` | `18df43a2f3b87a70f80b400852182cc42e2360f0e2d2f9f2429af7dc1f46b269` |
| `sql/files/defaultdata/py3/run` | `c93fe35ed64cf895e735478e6b7dd8140bef3df65659dd33a6f27fa9c78a7c74` |

### Deployed version manifests

Every apply writes `/opt/domjudge-compose/versions.txt` on each server:

* acm1: image references/IDs and every active compile bundle's DOMjudge MD5 hash,
  plus SHA-256 of each file in the bundle read from the database. This captures
  customized compiler flags and script edits.
* acm2–4: image references/IDs, `compile.sh` SHA-256 and the complete package
  version list from each submission chroot. It also runs `--version` for installed
  GCC, G++, javac, Java, CPython and PyPy3 inside that chroot.

To inspect or refresh a report on a deployed VM:

```sh
sudo cat /opt/domjudge-compose/versions.txt
cd /opt/domjudge-compose
sudo ./versions.sh acm-domjudge judgehost   # on acm2–4
sudo ./versions.sh acm-domjudge server      # on acm1
```

This preparation did not install Docker or start containers on the VMs, so no
runtime compiler report exists yet. The pinned image is the toolchain definition
until the first apply produces those reports.

## Preview, deployment and network constraints

From the repository root:

```sh
.venv/bin/ansible-playbook playbooks/domjudge.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass
```

Check mode previews packages and files and checks the host prerequisites. It
skips credential generation/transfer, Compose commands, image pulls and startup
checks. A first-install preview cannot prove Docker or registry connectivity.
Syntax checks and Compose schema tests run locally without a Docker daemon.

The role installs Ubuntu's `docker.io`, `docker-compose-v2` and `openssl`
packages. It requires Compose >= 2.20.0. Do not mix Ubuntu Docker packages with
Docker CE packages. For hosts already provisioned with Docker CE or offline
packages, set `docker_compose_install_packages: false`; the role still enables
Docker and checks the Compose version.

Servers need access to their configured apt mirrors and Docker Hub. If AUT
Internet access is restricted, establish the session using the existing user
script, or install the Ubuntu packages and preload images from a connected
machine. Use the exact digest references from inventory for `docker pull`,
`docker save` and `docker load`; verify that loaded images retain the requested
repository digest. Compose uses `--pull missing`, so it does not refresh pinned
images already available locally. The judgehost image is about 829 MB compressed.

The standalone playbook targets only acm1–4. For a worker-only convergence,
`--limit vm.acm2` still reads the existing credential on acm1 through a delegated,
read-only task; acm1 must already be deployed and reachable on the managed SSH
port. The limit does not install or change services on acm1.

## Credentials and operations

Database passwords are generated once in root-only files under
`/opt/domjudge-compose/secrets` on acm1. Compose mounts them as secrets via
`MYSQL_PASSWORD_FILE` and `MYSQL_ROOT_PASSWORD_FILE`. They are not in Git or
Compose environment values. Preserve them with the data volumes.

The DOMserver generates its initial admin and judgehost credentials. Ansible
reads the judgehost credential through the authenticated SSH connection,
checks it for password-mismatch markers and installs a root-only secret file on
each judge VM. Secret tasks suppress both normal output and diffs. To retrieve
the initial admin password deliberately, on acm1:

```sh
cd /opt/domjudge-compose
sudo docker compose exec -T domserver cat /opt/domjudge/domserver/etc/initial_admin_password.secret
```

If the judgehost API password is changed in the UI, update the server's
`restapi.secret` consistently or provide `domjudge_judgehost_password` through an
external Ansible Vault file using `-e @/secure/path/domjudge-vault.yml
--ask-vault-pass`. Set `domjudge_judgehost_username` too for a different API
account. Do not commit a plaintext override. A changed worker secret forces
container recreation so the startup script reloads the password. Database
password rotation requires changing the database account and secret together;
editing the file alone does not rotate an existing MariaDB account.

Inspect status and errors on any target:

```sh
cd /opt/domjudge-compose
sudo docker compose ps
sudo docker compose logs --tail 100
```

DOMserver startup logs include initial credentials; keep them private. The
Ansible startup task suppresses output for this reason. If startup fails,
inspect logs directly on the VM, fix configuration in Ansible and rerun.
After deployment, log in and submit sample solutions in every enabled language
and verify accepted, wrong-answer, compilation-error and time-limit verdicts.
Container/API checks do not substitute for those contest checks.

## Backup, upgrade and recovery

Before upgrades, stop judging and take a consistent MariaDB dump plus backups of
the DOMserver `etc` volume and acm1's secret files. Keep the database dump and
matching configuration/secrets together, encrypted outside Git. A dump command
on acm1 (run from a root shell so the output is protected) is:

```sh
cd /opt/domjudge-compose
umask 077
docker compose exec -T mariadb sh -ec 'export MYSQL_PWD="$(cat /run/secrets/mysql_root_password)"; exec mariadb-dump -uroot --single-transaction --routines --events domjudge' > /secure/backup/domjudge.sql
```

Upgrading DOMjudge can migrate the database. The persisted `etc` volume also
contains release files; review its contents against the target release during
an upgrade. This playbook prepares a fresh deployment and repeat convergence,
not an unattended migration of an existing contest. Restore the matching dump,
configuration and image digests if a migration must be rolled back. Reverting
only the image may not undo a database schema upgrade.

For an ordinary restart, `sudo docker compose restart` preserves storage.
`sudo docker compose down` stops services and retains named volumes. Never use
`down --volumes` for recovery: it deletes contest data and server credentials.
If a deployment fails, correct the cause and rerun Ansible; generated passwords
are retained, and `compose up` converges the existing project.
