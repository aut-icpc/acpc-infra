# DOMjudge deployment and versions

First prepared on 2026-11-03 from the [AUT reference Compose setup](https://github.com/aut-icpc/containerized-DOMjudge)
and the [official image documentation](https://github.com/DOMjudge/domjudge-packaging/tree/main/docker);
moved to DOMjudge **9.0.2** and our own images on 2026-12-05.

## Version and images

DOMjudge **9.0.2** (14 November 2026) is the latest stable release and a security release (teams
answering other teams' clarifications, hidden problems shown to teams, runguard `no_new_privs`,
HTML escaping and more). 10.0 is in development only. Take 9.0.3 when it appears: patch releases
only carry fixes.

Docker Hub's official images stop at 9.0.1, and ACPC changes DOMjudge's interface, so the images
are built from our fork, [aut-icpc/domjudge-2026](https://github.com/aut-icpc/domjudge-2026):

* Branch `acpc-2026` (the default) is tag `9.0.2` plus ACPC's commits.
* A tag on that branch named `9.0.2-acpc.<n>` runs `.github/workflows/acpc-images.yml`. It builds
  with DOMjudge's own packaging scripts (`DOMjudge/domjudge-packaging`, `docker/build-domserver.sh`
  and `build-judgehost.sh`, unchanged, at a pinned commit) from a source archive of the tag made
  like DOMjudge's `make_release.sh`, and pushes to two registries:
  `docker.io/ariahm/domjudge-{domserver,judgehost}:<tag>` (public) and
  `ghcr.io/aut-icpc/domjudge-2026/{domserver,judgehost}:<tag>` (private until an org admin makes
  the packages public). The run summary lists the digests, which differ per registry.
* To deploy a new build, set `domjudge_image_tag` and both digests in
  `inventory/group_vars/domjudge.yml`. Images are pinned by digest, so every judgehost runs the same
  compilers.

Inventory pins `9.0.2-acpc.3` (run 47659155800, 2026-12-06), which introduced the World Finals
2026 toolchain. The last verified deployment used `acpc.2` (run 47528606617, GCC 13 with
GNU C11/C++20 and PyPy 3.9). See [Full VM reapply](#full-vm-reapply) for the pending release.
Compressed sizes: domserver 174 MiB, judgehost 879 MiB (794 MiB before Kotlin), MariaDB 10.11 (pinned
by digest) about 100 MiB: about 2.9 GiB to download for acm1-4 together. The build's check step
printed: gcc/g++ 13.3.0-6ubuntu2~24.04, OpenJDK 21.0.8, PyPy 7.3.15, kotlinc-jvm 1.9.24, and the
packages equal to ICPC's 2026 list.

Docker Hub refuses Iranian addresses, so Docker on the VMs pulls Docker Hub images through Iranian
mirrors (`docker_registry_mirrors` in role `docker_compose`, which also turns on `live-restore` so a
dockerd restart leaves the containers running), tried in order: `docker.mobinhost.com` (served our
judgehost image at ~11 MB/s from acm4 on 2026-12-05), `registry.docker.ir` (~1.5 MB/s),
`docker.arvancloud.ir` (only images it already has: MariaDB, SeaweedFS, not ours). All returned exactly
our digests; the images are pinned by digest, so a mirror cannot change them unnoticed. The mirrors
are behind AUT's login portal like everything else: log the VMs in first, and out again afterwards (README,
"Notes for running it"). AUT allows **two devices
online per account**: log in only the VMs that are pulling, or use more accounts.

To use GHCR instead (e.g. if the mirror fails), point the image variables at the `ghcr.io` names
and digests. While those packages are private, give `domjudge_registry_username` and
`domjudge_registry_password` (a token that can read packages) from a Vault file,
`-e @/secure/path/vault.yml --ask-vault-pass`; the role logs in before pulling (credentials end up
in `/root/.docker/config.json` on each VM).

## Placement

| Host | Runs |
| --- | --- |
| vm.acm1 | DOMserver at `http://198.18.130.11/`, MariaDB (no host port), backups |
| vm.acm2-4 | two judgedaemons each, on CPUs 1 and 2 |
| vm.acm5 | nothing from DOMjudge (control VM; it has the 50 GB disk) |

The VMs run on different physical CPUs: acm2 and acm3 on Xeon E5-2687W v4 (3.0 GHz), acm4 on
E5-2690 v4 (2.6 GHz), acm1 and acm5 on Xeon Gold 6148 (2.4 GHz). By base clock acm4 looked slower, but a
single-thread probe on 2026-12-10 put it level with acm2 and acm3 (within 3%; both turbo to 3.5 GHz) and the
Gold 6148 about 9% faster ([capacity.md](capacity.md)). Confirm with the jury's solutions timed on every
judgehost before the contest; never judge on the Gold 6148 (it also has AVX-512, the others not). Planned:
one 8-vCPU judgehost per E5 v4 server. Rehearse 12 judgedaemons for the shuffled set and
18 for overlapping easy problems. See the [capacity rehearsal plan](judgehost-replay.md#campus-rehearsal).

## What the deployment does

On every DOMjudge VM:

* Installs Ubuntu's `docker.io` and `docker-compose-v2` (role `docker_compose`) and **holds** them
  and containerd/runc (`domjudge_hold_packages`): an upgrade, unattended or by hand, restarts
  dockerd and every container. (Upgrades do happen here: one replaced acm1's SSH configuration on
  2026-11-16.) Release the hold between contests with `-e domjudge_hold_packages=false`.
* Refuses to deploy if the clock is not NTP-synchronised (`domjudge_require_ntp`; chrony from
  the faculty's server, 198.18.129.25).
* Logs in to the registry if credentials are given, starts the Compose project and waits for the
  health checks.
* Checks `api/v4/info`: the DOMserver must report version `domjudge_version` in `prod` mode.

On acm1 (the server):

* MariaDB with DOMjudge's settings (`roles/domjudge/defaults/main.yml`): `max_connections` 1000,
  `max_allowed_packet` 256M, `innodb_log_file_size` 2G, buffer pool 1G, 10000 open files. The config
  checker (Jury > Config checker) wants the packet at least 2x and the redo log at least 10x the
  largest test case or output limit: these allow 128 MB.
* Database passwords generated once in root-only files under `/opt/domjudge-compose/secrets`,
  passed as `MYSQL_PASSWORD_FILE` / `MYSQL_ROOT_PASSWORD_FILE` (the image's start script prefers the
  files over the image's built-in defaults, which is what Docker's `SecretsUsedInArgOrEnv`
  warning during the image build is about).
* Backups (below).

On the judgehosts:

* Each judgedaemon runs submissions as its own user: uid/gid `domjudge_run_uid_gid_base` (62860)
  plus its daemon id. The kernel counts processes per uid across containers, so two daemons sharing
  a uid could make one team's fork bomb fail another team's submission. The role checks these uids
  are unused on the host.
* Removes `apport` and sets `kernel.core_pattern = core` (`domjudge_remove_apport`). The core
  pattern is global to the kernel, so a crashing submission inside a container would otherwise be
  handed to the host's apport. DOMjudge's install guide says to remove it.
* Sets `isolcpus=1,2` on the kernel command line (`domjudge_isolate_cpus`), as DOMjudge recommends:
  only the judging, which is pinned there, runs on those CPUs. **It takes effect after a reboot**,
  which Ansible only does when asked: `-e domjudge_allow_reboot=true` (never during a contest).
  Until then the run reports that a reboot is pending; judging works meanwhile.
* Checks cgroup v2 with the cpu, cpuset and memory controllers and kernel >= 5.19, and that every
  worker registered with the DOMserver (`vm-acm2-judge-1`, `vm-acm2-judge-2`, ...).

Containers: `restart: unless-stopped`, health checks, logs limited to 3 x 10 MB. Judgehosts are
privileged with the host cgroup namespace and a writable `/sys/fs/cgroup`, as the official image
requires. The database and the DOMserver's `etc` directory are the named volumes
`acm-domjudge_mariadb_data` and `acm-domjudge_domserver_etc`.

## Network

HTTPS on port 443 for the contest PCs and staff (below, "HTTPS"); plain HTTP on port 80 stays for the
judgehosts (`domjudge_base_url`) and the checks. The contestant image reaches DOMjudge through its own
`contest` proxy (`contest_upstream` in the image repository), so teams never type this address.
`domjudge_listen_address` binds the published ports to one address; ports published by Docker bypass
UFW rules.

The VMs reach the internet only through AUT's login portal: log in first
(`./run --workflow aut-internet-login.yml`, see [running jobs](running-jobs.md)), or install the
packages and load the images from a connected machine (`docker save` / `docker load` of the exact
digest references; Compose uses `--pull missing`, so loaded images are not pulled again).

## Languages and compilers

Judged as at the **ICPC World Finals 2026**: C, C++, Java, Kotlin and Python 3 (PyPy3), the same
languages and flags, built into our images (aut-icpc/domjudge-2026, branch `acpc-2026`):

| Language | Version (WF 2026 image) | Compile | Run |
| --- | --- | --- | --- |
| C | gcc 14.2.0 | `gcc-14 -x c -g -O2 -std=gnu23 -static ... -lm` | |
| C++ | g++ 14.2.0 | `g++-14 -x c++ -g -O2 -std=gnu++23 -static ...` | |
| Java | OpenJDK 21.0.8 | `javac -encoding UTF-8 -sourcepath . -d .` | `-XX:+UseSerialGC -Xss64m -Xms/-Xmx` = memory limit |
| Kotlin | 1.9.24 | `kotlinc -d .` | the same JVM flags |
| Python 3 | PyPy 7.3.18 (Python 3.11) | `pypy3 -m py_compile` | `pypy3` |

Where the versions come from (since 2026-12-06, tag `9.0.2-acpc.3`): **ICPC's 2026 image itself**, read by
the contestant image's repository (its README, "The World Finals 2026 image"); until then ICPC's published
package list, which showed neither gcc 14's use nor PyPy's.

* C and C++: the image's `/usr/local/bin/compilegcc` and `compileg++` (gcc 14 with `gnu23` / `gnu++23`; 2025:
  gcc 13 with `gnu11` / `gnu++20`). Plain `gcc` and `g++` are still 13.3.0 there and in the chroot.
* Java and Kotlin: as the image's `compilejava`, `runjava`, `compilekotlin` and `runkotlin` (UTF-8, SerialGC,
  a 64 MB thread stack; the image gives the heap 1920 MB, DOMjudge the memory limit minus 128 MB, the same
  at a 2 GB limit). The image's `runc` and `runcpp` set a 2 GB stack; DOMjudge's runguard runs every program
  with an unlimited stack, inside the memory limit.
* PyPy: **PyPy's own build** `pypy3.11-v7.3.18-linux64` (the image's `/opt`; sha256 from pypy.org), in the
  chroot at the same path with `pypy3` on its PATH; Ubuntu's PyPy 3.9 is no longer installed. Kotlin 1.9.24
  as before.
* Ubuntu's packages: `snapshot.ubuntu.com` at **2025-09-15** (the workflow's `UBUNTU_SNAPSHOT`), which holds
  1,710 of the image's 1,724 package versions, among them gcc-13/g++-13 13.3.0-6ubuntu2~24.04, gcc-14/g++-14
  14.2.0-4ubuntu2~24.04, OpenJDK 21.0.8+9~us1-0ubuntu1~24.04.1 and libc6 2.39-0ubuntu8.5; the build fails unless
  these match. It then compiles a C23, a C++23 and a Python 3.10+ program with the commands above inside the
  chroot.
* DOMjudge's Docker image alone would judge with whatever Ubuntu has on build day and without
  Kotlin: ICPC's World Finals judge on machines running ICPC's own image, and DOMjudge's World Finals
  setup copies ICPC's kotlinc into the submission environment. The workflow does the same, with PyPy too.

**ICPC's published flags differ, and are not used** (decided 2026-12-10): the World Finals web page
(icpc.global/worldfinals/programming-environment, 2026-07-28, "cloned from 49th WF Baku") and the Technical
Notes inside the 2026 image (the ICPC NAC 2025 file) give gcc 13.2 with `gnu11`/`gnu++20`, PyPy 7.3.15 and
OpenJDK 21.0.4. The image's own scripts (dated 2026-07-13) say gcc-14 with `gnu23`/`gnu++23` and PyPy
7.3.18, and the image's packages are gcc 13.3.0 and OpenJDK 21.0.8, so the published numbers are a stale
copy. What teams test with must be what judges: the scripts win. (`9.0.2-acpc.2` had followed the published
flags.) The WF judge's own configuration (PC^2) is not published.

Differences from the image's scripts, both DOMjudge's and both kept: Java's and Kotlin's heap is the memory
limit minus 128 MiB (the scripts: a fixed 1920m, the same at a 2 GiB limit; it scales with other limits),
and C/C++ run with an unlimited stack inside the memory limit (runguard always sets it; the scripts: 2 GiB,
the same up to a 2 GiB limit). Pragmas (`#pragma GCC optimize/target`) cannot be turned off by a flag; the
contestant image's Technical Notes tell teams not to use them (ICPC's wording), and a run error from an
instruction the judging CPU lacks is the team's.

The contestant image follows the same 2026 image since 2026-12-06 (built from the same snapshot), so teams
and judge compile with the same versions and flags.

Compile scripts in the database, to recognise edits (C and C++ are ACPC's, the rest DOMjudge
9.0.2's, tag object `525f21b2`, commit `9798a810`):

| Script | SHA-256 |
| --- | --- |
| `judge/compile.sh` | `5355e83e19d9274a67cbff3b242c66f544d3a82bd07bf67ef0d4895b8b2b426d` |
| `sql/files/defaultdata/c/run` (ACPC) | `09349727fb8ad45b1efd6655c3ed5db3ca1246e22c4863f52183a7a9224d5690` |
| `sql/files/defaultdata/cpp/run` (ACPC) | `712fe29c47b874faabeba7511fec596b1ad4206112ea3962056a351d3e6044b1` |
| `sql/files/defaultdata/java_javac/run` | `30154689edf06de1283c2f75f4df7a30fca9a30fb6ae25eb254a66f0cbadaf54` |
| `sql/files/defaultdata/java_javac_detect/run` | `18df43a2f3b87a70f80b400852182cc42e2360f0e2d2f9f2429af7dc1f46b269` |
| `sql/files/defaultdata/py3/run` | `c93fe35ed64cf895e735478e6b7dd8140bef3df65659dd33a6f27fa9c78a7c74` |
| `sql/files/defaultdata/kt/run` | `b366e8b3e1295f1e092414f7c7516d8e43511f8b2031bbd7f3e5561010bf3741` |

Kotlin is enabled for submission and detects its main class like Java (DOMjudge's default: disabled,
main class typed by the team). These settings are the defaults a new database starts with; on an
existing database change them in the jury interface.

Every deployment writes `/opt/domjudge-compose/versions.txt` on each VM:

* acm1: image references and IDs, and every active compile script's DOMjudge MD5 and the SHA-256
  of each of its files as stored in the database (so edits made in the jury interface show).
* acm2-4: image references and IDs, `compile.sh`'s SHA-256, the chroot's package list and
  `--version` of gcc, g++, javac, java, python3, pypy3 and kotlinc inside the chroot.

```sh
sudo cat /opt/domjudge-compose/versions.txt
cd /opt/domjudge-compose
sudo ./versions.sh acm-domjudge judgehost   # on acm2-4
sudo ./versions.sh acm-domjudge server      # on acm1
```

## Full VM reapply

**Pending on vm.acm1–5 as of 2026-12-15.** The remote `acpc-2026` branch in
`aut-icpc/domjudge-2026` points to `477e683e`. Its latest release tag,
`9.0.2-acpc.3`, points to `80998edb`. The untagged commit adds a 10-second team-page
refresh to the DOMserver and builds the C++ precompiled header into the judgehost image.
[Parallel judging](#parallel-judging) is a separate API setting that Ansible can apply
to the existing server.

1. **Release both images.** Recheck the remote tags before publishing. The next available
   tag at this check was `9.0.2-acpc.4` for `477e683e`. Pushing the tag triggers
   `acpc-images.yml`. Wait for both images to publish, then update `domjudge_image_tag`,
   `domjudge_domserver_image` and `domjudge_judgehost_image` together in
   `inventory/group_vars/domjudge.yml` using the **Docker Hub** digests from the run summary.
   Compose uses `--pull missing`. Reapplying unchanged pins will keep selecting acpc.3.
2. **Prepare the VMs.** Arrange [image downloads](#network) on acm1–4, using the AUT
   portal on at most two VMs at a time and logging out after each batch. Run
   `playbooks/domjudge-backup.yml` and verify the backup before the upgrade.
   DOMjudge retains existing database compile scripts. The December 6 plan called for a
   fresh demo database. Treat any reset as a separate destructive operation and confirm
   the data is still disposable first. If retaining the database, update the C and C++
   compile scripts in the jury interface for GCC 14 and GNU C23/C++23.
3. **Reapply all five VMs.** Preview each playbook with `--check --diff` before applying,
   using the usual inventory credentials and `--vault-id acpc-pki@prompt`.
   Run `playbooks/site.yml` for the base configuration, DOMserver, judgehosts and control
   services. Then run `playbooks/monitoring.yml` separately. It is not imported by
   `site.yml`. The current inventory still configures two judgedaemons per judgehost.
4. **Verify before clearing the pending status.** Check the running image digests, the
   10-second team-page refresh, parallel judging, worker poll ages and precompiled header
   checks. Confirm GCC 14 and PyPy 7.3.18 in the worker version manifests. Run
   `playbooks/domjudge-smoke.yml` against the demo for all five languages and verify
   the monitoring targets and alerts. Update the README and `deployment_stage_note`
   with what actually ran. Keep the test stage until the remaining contest checks pass.

## Preview and deployment

From the repository root:

```sh
.venv/bin/ansible-playbook playbooks/domjudge.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass
# when no contest is running, to activate isolcpus:
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass -e domjudge_allow_reboot=true
```

Check mode previews packages and files and checks the host prerequisites. It skips credential
generation, Compose, image pulls and startup checks, so a first preview cannot prove that Docker or
the registry are reachable. The unit tests render the Compose files and validate them with
`docker compose config` (no daemon needed), and check the backup script with `bash -n`.

The playbook deploys acm1 first, then the judgehosts one at a time. `--limit vm.acm2` still reads
the judgehost credential from acm1 (read-only); acm1 must be deployed already.

## Parallel judging

The role defaults to `domjudge_enable_parallel_judging: true`. Idle judgedaemons can
share the remaining test cases of an active submission when no unstarted submissions
are waiting. The number of daemons and CPU assignments stay unchanged.

On a running DOMserver, preview and apply only this setting with the existing admin
password in `acpc-pki/domjudge-admin.vault`. The playbook targets the DOMserver group,
reads the admin API, skips unchanged settings and checks the response after writing.
It does not pull images or restart services.

```sh
.venv/bin/ansible-playbook playbooks/domjudge-parallel.yml --vault-id acpc-pki@prompt --check --diff
.venv/bin/ansible-playbook playbooks/domjudge-parallel.yml --vault-id acpc-pki@prompt
```

For a sequential comparison or rollback, append `-e domjudge_enable_parallel_judging=false`.
Set the variable in inventory to keep that override across deployments.

The full server deployment manages this option alongside printing and login methods
when the admin vault is present. DOMjudge 9.0.2 clears omitted checkboxes and login
methods on a configuration PUT. Both paths preserve the current values of those
fields unless explicitly managed. Review any settings cleared by earlier deployments
in the jury interface. The role cannot infer their earlier values.

## HTTPS

Since 2026-12-06 (`domjudge_tls_enabled`). Without it, a team's DOMjudge password, which is also its S3
and backup key, would cross the lab network in clear text: from `submit` and from the login page.

- **How:** an nginx container (`tls` in `compose.yml`, `domjudge_tls_image`, pinned) on the host's
  network terminates TLS on `domjudge_listen_address:443` and passes requests to the DOMserver's port 80.
  The DOMserver sees them come from the Docker gateway, which its start script already trusts as a proxy,
  so it takes the client's address and scheme from `X-Forwarded-*`. The contest PCs' nginx sends the
  scheme the team's browser used (`http://contest` or `https://contest`), so DOMjudge's links keep it;
  anyone else is taken as HTTPS. The event feed is not buffered.
- **The contest PCs** keep using `http://contest` on the PC itself. Only the PC's nginx talks to acm1,
  over TLS, and it accepts only a certificate from ACPC's CA with the name `judge.acpc.internal`.
  Otherwise it sends nothing and the team sees an error (502).
- **The certificate** comes from ACPC's own CA, kept in the private repository **aut-icpc/acpc-pki**
  (its README has the procedures): `ca.crt`, `judge.crt`, and their keys encrypted
  with **the PKI's own vault password** (vault ID `acpc-pki`; not anyone's personal vault, which holds
  their own logins). Not here: this repository is public, and the certificate
  names acm1's address. The playbook reads it from a checkout next to this repository (`../acpc-pki`), or
  from `ACPC_PKI_DIR`. It copies the certificate, its key (decrypted
  on the way, root-only on acm1) and the CA to `/opt/domjudge-compose/tls/`.
- **Checks on every run:** the certificate must match acm1's address and be valid for 14 more days;
  after start, `api/v4/info` must answer over HTTPS with the certificate checked against the CA.
- **Judgehosts** stay on HTTP (`domjudge_base_url`): their traffic stays on the server network and carries
  only the judgehost account, not team passwords. Moving them to HTTPS needs the CA inside the judgehost
  image (not done).
- **Tested** (2026-12-06, rootless podman, the rendered configuration with nginx 1.30 and the contestant
  image's nginx, a throwaway CA): the right certificate passes, with `Host`, scheme, port and the client's
  address handed on; an impostor certificate or a wrong name gives the PC a 502; plain HTTP on 443 gets
  400. **Deployed on acm1 2026-12-06** (the DOMserver and MariaDB kept running; only `tls` started):
  `api/v4/info` answers over HTTPS with the certificate checked against the CA, by address and by
  `judge.acpc.internal`, and is refused without the CA; HTTP still answers. A request as the contest PCs'
  nginx sends it (`Host: contest`, the browser's scheme) gets DOMjudge's links with that scheme
  (`http://contest/api/doc`; the login redirect to `http://contest/login`).
- **Costs:** a second container on acm1 and one more image to pull (nginx, about 20 MB); a certificate to
  renew yearly. Port 80 stays open, so DOMjudge is still reachable over HTTP from the network: the contest
  PCs' firewall allows only 443, and staff should use `https://`.

Procedures (the PKI's vault password in a file only for the session):

```sh
# 0. Once: the PKI next to this repository (or export ACPC_PKI_DIR=/path/to/acpc-pki)
git clone https://github.com/aut-icpc/acpc-pki.git ../acpc-pki
umask 077; read -rs p; printf '%s\n' "$p" > /tmp/acpc-pki-pass; unset p    # the PKI's vault password

# 1. A certificate for acm1 (first time, yearly, or when its address changes), in the image repository:
../acpc-pki/pki.sh check            # what exists, what expires
../acpc-pki/pki.sh issue judge DNS:judge.acpc.internal,IP:<acm1's address>
#    commit and push judge.crt and judge.key.vault in acpc-pki, so the others have them

# 2. Deploy it (the VMs need AUT's portal for the first pull of the nginx image):
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --vault-id acpc-pki@/tmp/acpc-pki-pass --limit vm.acm1
#    (add your own vault's options, e.g. -e @~/.config/acm/secrets.yml --vault-id default@prompt, if needed)

# 3. Check from any machine with the image repository:
curl --cacert ../acpc-pki/ca.crt https://<acm1's address>/api/v4/info

rm -f /tmp/acpc-pki-pass
```

Deploy HTTPS on acm1 **before** giving the contest PCs an image whose `contest_upstream` is `https://`:
until acm1 answers on 443, those PCs cannot reach the judge. Renewing the certificate needs no change to
the image (it trusts the CA and checks the name). A new CA does, as does a new address for acm1 (the image's
`contest_upstream` and firewall). Staff can import `ca.crt` into their browser. Its name constraints
limit it to ACPC's names and addresses (acpc-pki's README).

## Credentials

The DOMserver generates the initial admin password and the judgehost API credential. Ansible reads
the judgehost credential over SSH, checks it, and installs it root-only on each judgehost; secret
tasks hide their output and diffs. To read the admin password, on acm1:

```sh
cd /opt/domjudge-compose
sudo docker compose exec -T domserver cat /opt/domjudge/domserver/etc/initial_admin_password.secret
```

Since 2026-12-06 the role sets it from aut-icpc/acpc-pki's `domjudge-admin.vault` (vault ID `acpc-pki`)
wherever it does not work yet, so a fresh database gets it too; read it with
`ansible-vault view --vault-id acpc-pki@prompt domjudge-admin.vault` in acpc-pki. If the judgehost API password is changed in the interface, update
`restapi.secret` on the server or pass `domjudge_judgehost_password` from a Vault file; a changed
worker secret recreates the containers. Rotating a database password means changing the MariaDB
account and the secret file together. The DOMserver's startup log contains the initial credentials:
keep it private.

```sh
cd /opt/domjudge-compose
sudo docker compose ps
sudo docker compose logs --tail 100
```

`playbooks/domjudge-smoke.yml` submits "Hello world!" in every language to the demo contest (as the
admin, for a demo team) and requires all accepted; the C one uses `constexpr` (C23), the C++ one
`std::println` (C++23, GCC 14), the Python one `match` (Python 3.10+), so it also checks the World Finals 2026
flags and versions (since 2026-12-06; before: `std::format`, `-std=gnu++20`), and Kotlin gives no main class. It is a smoke test, not a load test. Passed on
2026-12-05 after the judgehosts' reboot (isolcpus active): C, C++, Java, Kotlin, Python 3 all AC.

After deploying, run the contest-day checklist (CEIT-SSC/acm-knowledge-sharing,
`domjudge/domjudge_checklist.md`), open the config checker, and submit sample solutions in every
enabled language: accepted, wrong answer, compile error, time limit, run error.

## Backups

On acm1, `domjudge-backup.timer` runs `/usr/local/sbin/domjudge-backup` every 15 minutes
(`domjudge_backup_interval`; also 5 minutes after boot) and keeps the newest 8
(`domjudge_backup_keep`) in `/var/backups/domjudge/<date>-<time>/` (root only):

* `domjudge.sql.gz`: `mariadb-dump --single-transaction` (consistent without stopping judging),
* `domserver-etc.tar.gz`: the DOMserver's `etc` (judgehost and admin credentials),
* `secrets.tar.gz`: the database passwords,
* `SHA256SUMS`.

A backup is written to a hidden `.partial` directory and renamed when complete, so a listed backup
is always whole. Test cases are stored in the database, so dumps grow with the problem set: check
the size of the first one against acm1's free space.

To take one now and copy it to this computer (`backups/`, git-ignored; it holds credentials):

```sh
.venv/bin/ansible-playbook playbooks/domjudge-backup.yml --ask-become-pass
```

Restore, on acm1, into a stopped DOMserver:

```sh
cd /opt/domjudge-compose
b=/var/backups/domjudge/<backup>
sudo sh -c "cd $b && sha256sum -c SHA256SUMS"
sudo docker compose stop domserver
sudo gunzip -c "$b/domjudge.sql.gz" | sudo docker compose exec -T mariadb sh -ec \
  'export MYSQL_PWD="$(cat /run/secrets/mysql_root_password)"; exec mariadb -uroot domjudge'
sudo docker compose start domserver
```

On a new server, put `secrets/` back from `secrets.tar.gz` before the first deployment and the
DOMserver's `etc` from `domserver-etc.tar.gz` into its volume, then load the dump.

## Upgrades and recovery

Before an upgrade, take a backup and stop judging. A new DOMjudge version can migrate the database;
going back to the old image does not undo that, so keep the backup with the image digests it
belongs to. `sudo docker compose restart` keeps all data; `docker compose down` keeps the named
volumes. Never use `down --volumes`: it deletes the contest data and the credentials. If a
deployment fails, fix the cause in Ansible and run it again; generated passwords are kept and
`compose up` converges the existing project.

## Recover a silent judgehost

A container can be healthy according to Docker while its PHP process waits on a stale connection.
On 2026-12-13 both acm4 workers had stopped polling for seven days. The VMs, containers and fresh
API requests were healthy. The [incident investigation](acm4-incident.md) points to a network service restart
during unattended upgrades. The deployed judgedaemon has
no explicit overall cURL timeout. A process check alone cannot establish progress.

Inspect the queue and poll ages first. On an idle VM with no in-progress judging, preview and
restart only registered, enabled workers with a poll age above 120 seconds. Always specify the
affected host. This uses the installed containers and existing credentials. It waits for a new
server-side poll after each restart. No image pull or automatic restarts during judging.

```sh
ansible-playbook playbooks/domjudge-recover.yml --limit vm.acm4 --ask-become-pass --check --diff
ansible-playbook playbooks/domjudge-recover.yml --limit vm.acm4 --ask-become-pass
```

Check for fresh polls in Grafana, then confirm assigned runs with
`ansible-playbook tools/capacity/domserver_status.yml --limit vm.acm1 --ask-become-pass` after
test submissions. The normal deployment also checks poll freshness.

## Precompiled C++ header

Since 2026-12-13 the role builds or verifies `bits/stdc++.h.gch` inside every judgehost's
`/chroot/domjudge` after Compose starts. The deployed acpc.2 compiler uses g++ 13 and GNU C++20.
Images with g++-14 use GNU C++23. Both use the matching `-g -O2 -static` settings. The script
checks GCC's `-H` trace for an actual PCH hit and runs a probe that must output 42.
The compiler can fall back to ordinary includes when macros, preceding code or flags differ.
Recheck the C++ compile script in the database on upgrades. The [offline compiler checks](judgehost-replay.md#compiler-checks)
cover GCC 13 and 14, including examples of silent fallback.

The files survive a container restart. Recreating a container outside Ansible loses a locally built
header. Rerun this standalone playbook after such a recreation. It uses no internet, changes no
contest data and leaves the running image versions intact. Check mode reports missing files.
Apply tests existing headers and builds missing ones serially, so run between judging sessions.

```sh
ansible-playbook playbooks/domjudge-pch.yml --limit domjudge_judgehosts --ask-become-pass --check --diff
ansible-playbook playbooks/domjudge-pch.yml --limit domjudge_judgehosts --ask-become-pass
```
