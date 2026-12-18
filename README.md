# ACM infrastructure

## Status

**Full reapply pending on vm.acm1–5.** Follow the [release and rollout checklist](docs/domjudge.md#full-vm-reapply).
The last verified deployment used `9.0.2-acpc.2`, inventory pins `9.0.2-acpc.3`,
and the latest DOMjudge changes still need a release. Run both `playbooks/site.yml`
and `playbooks/monitoring.yml` after updating the image pins.

**TEST DEPLOYMENT, NOT FINAL** (`deployment_stage: test` in `inventory/group_vars/all.yml`; every
playbook prints this). Set up so the contestant image can be tested against real servers:

| VM | Runs | State |
| --- | --- | --- |
| vm.acm1 | DOMjudge server, MariaDB, backups, HTTPS (TLS proxy, since 2026-12-06) | [Bounded demo benchmark](docs/domserver-measurements.md) on 2026-12-13. Full contest stress test and checks pending. |
| vm.acm2-4 | DOMjudge judgehosts (2 each) | All six verified judging with the precompiled header on 2026-12-14. See the [acm4 incident](docs/acm4-incident.md) and [recovery steps](docs/domjudge.md#recover-a-silent-judgehost). |
| vm.acm5 | backups (rest-server), ACPC's API with the print job list; the staff's way into the contest PCs (SSH) | **deployed 2026-12-09** (docs/control.md), backups load-tested the same day (item 6); printing to be redone by hand (item 7) |

Done on 2026-12-05: everything deployed; judgehosts rebooted with `isolcpus` active; the smoke test
(`playbooks/domjudge-smoke.yml`) accepted one submission per language; the contestant image tested
against these servers end to end (team login checked by S3, backup uploaded, C++ and Kotlin submitted
with the image's `submit`: AC). For that test the demo contest has a team and user `team01` (the image's
test team, same password), made through the API by hand: remove them before real use. On 2026-12-06 the
demo contest was restarted through the API (`start_time` with `force`; it ran until 15:08 +03:30 that day;
reopen it the same way for later tests) and the image's `submit` was judged AC in all five languages; then
HTTPS was deployed on acm1 (item 11).

### Remaining work

Before any real use:

1. [Release the new images and reapply all five VMs](docs/domjudge.md#full-vm-reapply).
   Verify the World Finals 2026 compile scripts, parallel judging and 10-second team-page
   refresh. Remove the test team `team01` after the contestant image's lab test.
2. Contest data: import the real teams and affiliations (the same names and passwords as the contestant
   image's team list, so its `submit` can log in), the problems, the contest and its time limits.
   **Every new team list (a new contest day) purges all backups** (decided 2026-12-08, contestant image
   `TODO.md` item 5): first wipe every team's repository on the backup server (item 6) and load the new
   teams, then DOMjudge's import, then the signed list goes to the PCs, which purge their own copies.
3. Time jury solutions on all participating workers and check their poll ages in Grafana.
   The December 10 probe put acm4 within 3% of acm2 and acm3 ([placement](docs/domjudge.md#placement)).
4. **Stress test** DOMjudge: every team submitting at once, judging throughput, the scoreboard under load
   (still pending after the [December 13 demo replay](docs/domserver-measurements.md), which used one team).
   **Updated 2026-12-14** ([replay, compiler checks and revised model](docs/judgehost-replay.md)).
   A stays easiest and the remaining problems are shuffled. Rehearse 12 workers first for
   that plan, then 18 prewarmed workers for overlapping easy A and B submissions. Keep acm1
   at 4 vCPU and 8 GB. Test 21 if all teams must be able to submit simultaneously. Include
   the [historical closing rush](docs/capacity.md#historical-openings-and-finishes).
   The six-worker demo used one hidden team. No capacity change has been deployed.
5. DOMjudge's config checker and the contest-day checklist (docs/domjudge.md).
5b. No second login in the browser (decided 2026-12-07): the image's nginx sends DOMjudge's
    `X-DOMjudge-Login` and `X-DOMjudge-Pass` for the team logged in on the PC, and role `domjudge` sets
    `auth_methods: [xheaders]` through the API (written 2026-12-08, with the next deployment). DOMjudge's
    login page then offers a one-click "log in" with them (it is not fully automatic).

vm.acm5 (docs/control.md; deployed 2026-12-09, the stand-in S3 server removed):

6. Backups: **written 2026-12-08** (role `backup_server`, docs/control.md "Backups"): restic's rest-server
   with one XFS filesystem per team, bcrypt hashes of the teams' tokens, TLS from ACPC's CA (acpc-pki's
   `control` certificate, made 2026-12-08). Tested: restic against a full server (the image's
   `tests/restic-full-test.sh`), and the image's backups, restores, token logins and records against
   rest-server and acpc-api in containers (the image's TODO.md). Deployed
   2026-12-09; load-tested the same day (the image's `tests/rest-load-test.sh`: 70 teams every 2 minutes, 350
   backups, none failed, 1-2 s each; all 70 at once, 15-28 s each).
7. Printing: **redone and deployed 2026-12-10** (docs/control.md, "Printing"): the printer is on no
   network, so a person prints by hand. DOMjudge's `acpc-print` posts each job to acpc-api on vm.acm5, which makes
   a PDF (team, seat, file, page X of Y), enforces 100 pages per team per 24 hours and lists the jobs at
   `/print` for the print person (icpcadmin's password; the browser's certificate warning clicked through, both
   the user's choices). Role `printing` now only removes the 2026-12-08 CUPS queue (removed on vm.acm5). Tested on
   the servers: DOMjudge's acpc-print (in the domserver container, as www-data) queued a job, the page refused it
   without a login, listed it with icpcadmin's password, the PDF came out right, Done moved it to the reprint list.
   Not yet tested: a team printing through the team page or `printfile` (needs a contest and a team login).
7b. **A contest day:** `playbooks/contest-day.yml` (docs/control.md): backup server, DOMjudge import, the
   signed list to every PC, in that order.
   The servers part tested 2026-12-09 (five lists loaded); the push to PCs needs PCs vm.acm5 can reach (a lab
   round). A PC that misses the push fetches the list from acpc-api (the image's TODO 2b), and a team still
   logged in is logged out (decided 2026-12-09).

Robustness:

8. Copy DOMjudge's backups off vm.acm1 (e.g. to vm.acm5).
9. Move the SSH settings into `/etc/ssh/sshd_config.d/`: an `openssh-server` upgrade replaced
   `sshd_config` on acm1 on 2026-11-16.
10. Replace the Ansible SSH key (`~/.ssh/acm_ansible`; it was sent over Telegram).
11. **HTTPS for DOMjudge: deployed on acm1 2026-12-06** (docs/domjudge.md, "HTTPS"): a TLS proxy
    on acm1 with a certificate from ACPC's CA, which lives in the contestant image's private repository
    (the private repository aut-icpc/acpc-pki, keys encrypted with the PKI's own vault password, vault ID
    `acpc-pki`). Left: renew the certificate yearly (`pki.sh check`); the judgehosts stay on HTTP.
    A public name (last year: `daavar.ce.aut.ac.ir`) and monitoring, if wanted.

Small:

12. Confirm PyPy3 and Kotlin against ICPC's 2026 image (their package list does not include them).
13. Optional: an org admin makes the GHCR packages public (Docker Hub covers it meanwhile).
14. **Boot and login records: deployed on vm.acm5 2026-12-06; HTTPS, bcrypt hashes, heartbeats and version
    warnings deployed 2026-12-09** (role `acpc_api`, docs/control.md, "API server"): every
    contest PC reports each boot and each team login and logout to `acpc-api` on vm.acm5, port 8631;
    staff run `sudo acpc-pcs` there (`--ips` for SSH). Tested on the controller
    (`tests/test_acpc_api.py`).
15. **Metrics, graphs and alerts: deployed 2026-12-10** ([docs/monitoring.md](docs/monitoring.md)):
    node_exporter on every VM, DOMjudge's own metrics (read-only account `metrics`), acpc-api's `/metrics` (the PCs
    through their heartbeats, the print queue), team backup use and certificate expiry from a textfile, Prometheus
    and Grafana in Docker on vm.acm5 with ACPC's alert rules and an overview dashboard. On deployment every target
    was up, all 13 rules loaded and none fired. **decide:** where alerts go (a Grafana screen in the staff room
    today; e-mail or a messenger need the internet, which the VMs reach only through AUT's portal).
15b. **decide: metrics from every contest PC?** Today the PCs report only through their heartbeat (every 5
    minutes: alive, versions, clock, the copy's state). Options: (a) nothing more; (b) a few more numbers in the
    heartbeat (load, memory and swap in use, the data area's use, failed units), turned into metrics by acpc-api:
    a few hundred bytes per heartbeat, no new listener, 5-minute resolution; (c) node_exporter on every PC: a
    listening port on 70 PCs (attack surface; the image's firewall would have to let vm.acm5 in on it), 70
    scrape targets, a change to the image. Recommended: (b), only if a contest-day question needs it (e.g. "was
    the PC that crashed out of memory?"); the logs on the stick already answer most of it afterwards.
15c. **TODO (asked 2026-12-10, not designed): Grafana and the print job list behind a VPN** that staff reach with an
    Xray client (v2rayN, v2rayNG, Nekoray...), so neither page is reachable from the contest or university network at
    all, only their passwords stand in the way today. Sketch: an Xray server on vm.acm5 (Xray-core from its GitHub
    release, pinned by sha256 like rest-server) with one inbound (e.g. VLESS over TLS with vm.acm5's certificate
    from ACPC's CA, or Shadowsocks), one client entry per staff member, its outbound allowed only to vm.acm5's own
    Grafana and print page; Grafana and the print page then listen on 127.0.0.1 only. Things to settle first:
    - the print page shares acpc-api's port 8631 with the PCs' API, which must stay reachable from the contest
      network: move `/print` to a second listener on 127.0.0.1 (a small change in acpc-api) rather than firewall it;
    - **decide:** the protocol (VLESS/TLS, Trojan, Shadowsocks; or a WireGuard server, which Xray clients can also
      reach through their WireGuard outbound) and how staff get their client config (a QR code per person);
    - the print person's PC needs the client too (its OS is unknown): with the VPN the print page is no longer
      "a browser is enough".
    Costs: one more service and port on vm.acm5, a client on every staff device, config to hand out and revoke.
16. When all is done: `deployment_stage: contest`.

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

The current local environment uses `--system-site-packages` to reuse installed
Python dependencies. No third-party Ansible collections are required.

Ansible connects as `sshuser` using its dedicated, passphrase-free Ed25519 key
at `~/.ssh/acm_ansible`. Its public key is `~/.ssh/acm_ansible.pub`; both are
outside this repository. SSH agent use is explicitly disabled for Ansible.
No agent setup or environment prefix is needed. The private key stays on the
controller. Root tasks use sudo separately through `become`; user script and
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

# SSH, access keys and user scripts on all five VMs (all are on port 2222 since 2026-12-05):
.venv/bin/ansible-playbook playbooks/site.yml --tags access,ssh,scripts --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/site.yml --tags access,ssh,scripts --ask-become-pass

# Everything, DOMjudge included:
.venv/bin/ansible-playbook playbooks/site.yml --ask-become-pass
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
using `KillMode=process`. It manages these global settings:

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

Check mode previews the main SSH config without restarting services or creating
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
AMD64, then deploys DOMjudge **9.0.2** from ACPC's own images
(`docker.io/ariahm/domjudge-*`, pulled through ArvanCloud's Docker Hub mirror;
built from the `acpc-2026` branch of aut-icpc/domjudge-2026 by tag; see the doc
below):

| Host | Services |
| --- | --- |
| vm.acm1 | DOMserver at `http://198.18.130.11/`, MariaDB, backups every 15 minutes |
| vm.acm2–4 | Two judgehost containers per VM, on CPUs 1 and 2 (isolated with `isolcpus`) |

acm5 is outside the DOMjudge groups. Both DOMjudge images and MariaDB are pinned
by digest. The role also holds the Docker packages, removes apport from the
judgehosts, gives each judgedaemon its own run user, sizes MariaDB for DOMjudge's
config checker and checks the API reports 9.0.2 in production mode.
`playbooks/domjudge-backup.yml` takes a backup and copies it here (`backups/`). Database passwords are generated once on acm1. Ansible retrieves the
judgehost credential from acm1 and installs it on the workers using root-only
files and suppressed logs. No manual secret editing is needed on a fresh install.

```sh
.venv/bin/ansible-playbook playbooks/domjudge.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass
```

The main `site.yml` imports this deployment. Use the standalone playbook to deploy
DOMjudge without running the SSH role. Check mode previews files and packages;
image pulls, secret generation, Compose validation, startup, API and registration
checks require an apply. Services restart with Docker after reboot.

The DOMserver role enables [parallel judging](docs/domjudge.md#parallel-judging)
when the admin vault is available. To preview just this setting on an existing
server, run `.venv/bin/ansible-playbook playbooks/domjudge-parallel.yml --vault-id acpc-pki@prompt --check --diff`.
Remove `--check --diff` to apply. This keeps the current workers and images.

See [DOMjudge operations and versions](docs/domjudge.md) for the images,
what the role does and why, compile-script versions, languages, backups,
restores and upgrades.

For existing workers, [recover stale daemons and build or verify precompiled headers](docs/domjudge.md#recover-a-silent-judgehost)
without pulling a new image. See [monitoring](docs/monitoring.md#all-team-judging-metrics-and-missing-judgehosts-deployed-2026-12-13)
for the all-team queue, worker alerts and dashboard update.

## Control VM

`playbooks/control.yml` puts the backup server and ACPC's API (with the print job list) on vm.acm5: see
[the control VM](docs/control.md).
