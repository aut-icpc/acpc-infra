# ACM infrastructure

## Status

**Test deployment.** Start with [the operations checklist](docs/readiness.md) for this week's
release, load and failure rehearsals, and [the rollout procedure](docs/domjudge.md#full-vm-reapply).
The table distinguishes the last recorded checks from pending inventory changes. A database wipe remains
a separate decision.

| Host | Last verified | Next deployment |
| --- | --- | --- |
| acm1 | 9.0.3-acpc.1, demo contest, MariaDB, 15-minute dumps, HTTPS for all clients, parallel judging | Contest problems and configuration |
| acm2–4 | Nine workers, CPUs 1–3, precompiled headers, GCC 14 C23/C++23, Kotlin and PyPy 3.11 | None |
| acm5 | Per-team restic, API with desks and PC health, manual PDF printing, Prometheus and Grafana (`control.yml` and `monitoring.yml` applied December 22) | None |

The [capacity evidence](docs/capacity.md) includes the measured demo, historical traffic and the
nine-worker projection. The [incident report](docs/acm4-incident.md) explains why worker progress
matters even when the containers are healthy. [Control operations](docs/control.md) covers roster
changes and desk mapping. [Monitoring](docs/monitoring.md) covers alerts. Staff VPN access is deferred.

Notes for running it: **AUT's portal keeps only about three devices of one account online, and the account
owner's own laptop or phone is one of them**: a further login drops the oldest session, which can be the owner's
own (it happened on 2026-12-10, with five VMs logged in one after another). So: log in **at most two VMs at a
time, only those that download**, and **log them out as soon as their downloads are done**, before the next
pair:

```sh
./run --limit 'vm.acm1:vm.acm5' --workflow aut-internet-login.yml -e @~/.config/acm/secrets.yml --ask-vault-pass
# ... the downloads (apt, image pulls) on those two ...
./run --limit 'vm.acm1:vm.acm5' --workflow aut-internet-logout.yml
```

Ansible is the source of truth for changes to `vm.acm1` through `vm.acm5`.
Add future configuration as roles under `roles/`, invoke them from
`playbooks/site.yml`, and put shared settings in `inventory/group_vars/acm.yml`.
Use `inventory/host_vars/<alias>.yml` for host-specific overrides.

## Run your own scripts and workflows

Put scripts in `jobs/`, then run them on all five servers:

```sh
./run hello.sh --label 'hello ACM'
./run --limit vm.acm1 hello.sh
./run --workflow example.yml
```

Put ordered chains of native Ansible tasks in `workflows/`. Use `--sudo` for
root tasks or `--serial 1` to process one server at a time. See
[running jobs](docs/running-jobs.md) for examples, arguments, previews, and
the native Ansible commands behind the launcher. The guide also shows how to
feed the AUT login helper credentials securely through Ansible Vault.

## Setup

The inventory is local: copy `inventory/hosts.yml.example` to `inventory/hosts.yml` (gitignored) and
fill in the VMs' real addresses, the SSH user and port, and the contest network. Addresses in this
repository's docs (198.18.x.y) and the port 2222 are placeholders. Secrets (AUT login, sudo password)
go in an Ansible Vault file outside the repository, e.g. `~/.config/acm/secrets.yml`
(`aut_username`, `aut_password`, `ansible_become_password`), passed with
`-e @~/.config/acm/secrets.yml --ask-vault-pass`.

Requires Python 3.12+ locally, Python 3 on the servers, the existing trusted SSH
host keys, `~/.ssh/acm_ansible`, and sudo access as `sshuser` for root tasks.

```sh
cd ~/Projects/acpc-infra   # wherever this repository is checked out
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Alternatively use system Ansible with `ANSIBLE_CONFIG=$PWD/ansible.cfg` and omit the
`.venv/bin/` prefix. Install the Python packages used by the tests, including PyYAML,
Jinja2 and bcrypt. The Docker Compose CLI validates rendered files without a running daemon.
No third-party Ansible collections are required. The full rollout also reads the adjacent
private acpc-pki and icpc-image checkouts, and domjudge-2026 (or `ACPC_DOMJUDGE_DIR`) for the two
corrected controllers. See [control operations](docs/control.md).

Ansible connects as `sshuser` using its dedicated, passphrase-free Ed25519 key
at `~/.ssh/acm_ansible`. Its public key is `~/.ssh/acm_ansible.pub`; both are
outside this repository. SSH agent use is disabled for these VM connections. Roster pushes to live PCs use a separate agent key.
The private key stays on the controller. Root tasks use sudo separately through `become`; user script and
public-key deployment run without sudo.

`playbooks/access.yml` and the `ansible_access` role install the public key
while preserving existing authorized keys. The role is also included in the
main playbook. To provision a new server, run it using an already-authorized
key before switching to the dedicated identity:

```sh
.venv/bin/ansible-playbook playbooks/access.yml \
  -e ansible_ssh_private_key_file=/path/to/existing/key
```

## User scripts

`roles/user_scripts/files/aut_internet.py` contains the supplied AUT Internet
script, unchanged. The `user_scripts` role creates `~/scipts` (the requested
spelling) and installs it as `~/scipts/aut_internet.py`, executable and owned by
the SSH user (`sshuser`). The destination directory can be overridden with
`user_scripts_directory`. Copy validation parses Python syntax without running
the script, and a `--help` check verifies that the installed executable starts.
Deployment does not contact AUT, prompt for AUT credentials, or
change Internet sessions.

The standalone playbook deploys to all five hosts without changing SSH settings
or requiring a sudo password:

```sh
.venv/bin/ansible-playbook playbooks/scripts.yml --check --diff
.venv/bin/ansible-playbook playbooks/scripts.yml
```

This role is also included in `playbooks/site.yml` with the `scripts` tag.
To run the installed script yourself on a server:

```sh
ssh vm.acm1 '~/scipts/aut_internet.py --status'
ssh -t vm.acm1 '~/scipts/aut_internet.py'
```

`--status` checks the portal; interactive mode can switch accounts when you
confirm and enter AUT credentials. Cookies and locking remain per user in that
server's home directory, as defined by the supplied script.

## Preview and apply

Run from the repository root so Ansible reads `ansible.cfg`.

```sh
.venv/bin/ansible-inventory --graph
.venv/bin/ansible-playbook playbooks/site.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v

# Preview one VM first, then verify a fresh login before proceeding to another.
.venv/bin/ansible-playbook playbooks/site.yml --limit vm.acm1 --tags access,ssh,scripts --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/site.yml --limit vm.acm1 --tags access,ssh,scripts --ask-become-pass

# Base, DOMjudge and control. Read docs/readiness.md first and stage images before downtime.
.venv/bin/ansible-playbook playbooks/site.yml --vault-id acpc-pki@prompt --ask-become-pass
.venv/bin/ansible-playbook playbooks/monitoring.yml --vault-id acpc-pki@prompt --ask-become-pass
```

History: acm2-5 were migrated on 2026-11-02. acm1 had been changed by hand, then an
`openssh-server` upgrade on 2026-11-16 replaced its `sshd_config` with the package's (port 22
again); `site.yml --limit vm.acm1 --tags access,ssh` restored it on 2026-12-05.

For an unattended run, `scripts/store-become-password.py` creates a temporary
mode-0600 sudo password file; use
`--become-password-file /tmp/acm-ansible-become-pass` and delete that file after
the run. Do not commit credentials. Use Ansible Vault or an external secret
store if persistent secrets become necessary.

## SSH behavior

The role currently supports Debian/Ubuntu with systemd and `ssh.service`
using `KillMode=process`. It manages these global settings in `/etc/ssh/sshd_config.d/00-acm.conf`. The role removes the old inline block and keeps the global include. The recovery timer covers the main file, drop-in and socket override.

```text
Port 2222
PubkeyAuthentication yes
PasswordAuthentication no
KbdInteractiveAuthentication no
AuthenticationMethods publickey
```

Other SSH configuration and existing `Match` blocks are preserved. The role
checks both global effective settings and settings for the connecting user;
conflicting include files or applicable `Match` blocks fail validation.

The playbook discovers whether 2222 is reachable, otherwise bootstraps via 22.
It processes hosts serially. For configuration changes it saves the previous
configuration and schedules a four-minute systemd rollback timer. It first
opens the current and target ports with key-only authentication, validates the
configuration, updates `ssh.socket` when active, and tests a fresh public-key
login without SSH connection sharing. It then removes the old listener and
verifies again before cancelling recovery. Active UFW gets an allow rule for
2222/tcp; other firewalls must already permit it. Existing firewall rules are
retained. The server's verified public host key is registered locally for the
new port. The local SSH alias is updated only after successful verification,
with a backup of `~/.ssh/config`.

Check mode previews the SSH config and drop-in without restarting services or creating
recovery timers. It cannot prove that a new listener will be reachable.

## Recovery

Failures trigger immediate rollback when the existing connection still works;
otherwise the timer restores the old configuration within four minutes.
Recovery copies remain in the root-only `/tmp/acm-ssh-*` directory reported by
the run. They may be cleared by reboot or system temporary-file cleanup.

From a working SSH session or VM console, manual restoration is:

```sh
sudo /bin/sh /tmp/acm-ssh-<run-id>/rollback.sh
```

If a migration fails, confirm which port is listening before retrying. Ansible
never copies private keys to the servers.

## DOMjudge with Docker Compose

`playbooks/domjudge.yml` installs Docker Engine and Compose v2 on Ubuntu 24.04
AMD64, then deploys DOMjudge **9.0.3** from ACPC's own images
(`docker.io/ariahm/domjudge-*`, pulled through the configured Docker Hub mirrors;
built from the `acpc-2026` branch of aut-icpc/domjudge-2026 by tag; see the doc
below):

| Host | Services |
| --- | --- |
| vm.acm1 | DOMserver at `https://198.18.130.11/`, MariaDB, backups every 15 minutes |
| vm.acm2–4 | Three judgehost containers per VM, on CPUs 1, 2 and 3 (isolated with `isolcpus`) |

acm5 is outside the DOMjudge groups. Both DOMjudge images and MariaDB are pinned
by digest. The role also holds the Docker packages, removes apport from the
judgehosts, gives each judgedaemon its own run user, sizes MariaDB for DOMjudge's
config checker and checks the API reports 9.0.3 in production mode.
`playbooks/domjudge-backup.yml` takes a backup and copies it here (`backups/`). Database passwords are generated once on acm1. Ansible retrieves the
judgehost credential from acm1 and installs it on the workers using root-only
files and suppressed logs. No manual secret editing is needed on a fresh install.

```sh
.venv/bin/ansible-playbook playbooks/domjudge.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ansible-playbook playbooks/domjudge.yml --vault-id acpc-pki@prompt --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/domjudge.yml --vault-id acpc-pki@prompt --ask-become-pass
```

The main `site.yml` imports this deployment. Use the standalone playbook to deploy
DOMjudge without running the SSH role. Check mode previews files and packages;
image pulls, secret generation, Compose validation, startup, API and registration
checks require an apply. Services restart with Docker after reboot.

The DOMserver role enables [parallel judging](docs/domjudge.md#parallel-judging)
when the admin vault is available. To preview just this setting on an existing
server, run `.venv/bin/ansible-playbook playbooks/domjudge-parallel.yml --ask-become-pass --vault-id acpc-pki@prompt --check --diff`.
Remove `--check --diff` to apply. This keeps the current workers and images.

After an upgrade is proven, `playbooks/judgehost-images.yml` removes every judgehost image except the
pinned one, one VM at a time (about 3.3 GB each on December 22, 2026). Rolling back then needs a download:

```sh
ansible-playbook playbooks/judgehost-images.yml --ask-become-pass --check
ansible-playbook playbooks/judgehost-images.yml --ask-become-pass
```

`playbooks/domjudge-disable-accounts.yml` disables the test accounts: see
[control operations](docs/control.md#a-contest-day-playbookscontest-dayyml).

See [DOMjudge operations and versions](docs/domjudge.md) for the images,
what the role does and why, compile-script versions, languages, backups,
restores and upgrades.

For existing workers, [recover stale daemons and build or verify precompiled headers](docs/domjudge.md#recover-a-silent-judgehost)
without pulling a new image. See [monitoring](docs/monitoring.md#all-team-judging-metrics-and-missing-judgehosts-deployed-2026-12-13)
for the all-team queue, worker alerts and dashboard update.

## Control VM

`playbooks/control.yml` puts the backup server and ACPC's API (with the print job list) on vm.acm5: see
[the control VM](docs/control.md).
