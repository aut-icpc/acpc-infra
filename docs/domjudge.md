# DOMjudge deployment and versions

First prepared on 2026-11-03 from the [AUT reference Compose setup](https://github.com/aut-icpc/containerized-DOMjudge)
and the [official image documentation](https://github.com/DOMjudge/domjudge-packaging/tree/main/docker);
moved to DOMjudge **9.0.2** and our own images on 2026-12-05.

## Version and images

DOMjudge [9.0.3](https://github.com/DOMjudge/domjudge/blob/9.0.3/ChangeLog) is the
December 17 security release. ACPC builds both images from
[aut-icpc/domjudge-2026](https://github.com/aut-icpc/domjudge-2026).

* Branch `acpc-2026` (the default) is tag `9.0.3` plus ACPC's commits.
* A tag on that branch named `9.0.3-acpc.<n>` runs `.github/workflows/acpc-images.yml`. It builds
  with DOMjudge's own packaging scripts (`DOMjudge/domjudge-packaging`, `docker/build-domserver.sh`
  and `build-judgehost.sh`, unchanged, at a pinned commit) from a source archive of the tag made
  like DOMjudge's `make_release.sh`, and pushes to two registries:
  `docker.io/ariahm/domjudge-{domserver,judgehost}:<tag>` (public) and
  `ghcr.io/aut-icpc/domjudge-2026/{domserver,judgehost}:<tag>` (private until an org admin makes
  the packages public). The run summary lists the digests, which differ per registry.
* To deploy a new build, set `domjudge_version`, `domjudge_image_tag` and both Docker Hub digests in
  `inventory/group_vars/domjudge.yml`. Images are pinned by digest, so every judgehost runs the same
  compilers. Align the image repository’s `submit_tag` and run `ansible/tools/check-submit.sh`.

Inventory targets [9.0.3-acpc.1](https://github.com/aut-icpc/domjudge-2026/actions/runs/50389150596)
at `135beadb`. The first build stopped before publication when its PCH probe closed GCC's trace
pipe early. The replacement waits for the compiler and link step to finish. Both actual PCH use and
the compiled program are checked. On December 19 the campus **test** fleet moved to `9.0.3-acpc.1` and kept its database.
Ansible applies corrections scoped to this digest. The DOMserver mounts two reviewed controllers
from the adjacent fork. The team page retains its ten-second refresh after merging the scoreboard,
and a request for inaccessible submission details returns 404. The judgehosts move the unchanged PyPy build to `/usr/local/lib` at startup so the submission chroot
can reach it. Remove these overrides when deploying an image that includes the fork fixes.

Docker Hub refuses Iranian addresses, so Docker on the VMs pulls Docker Hub images through Iranian
mirrors (`docker_registry_mirrors` in role `docker_compose`, which also turns on `live-restore` so a
dockerd restart leaves the containers running), tried in order: `docker.mobinhost.com` (served our
judgehost image at ~11 MB/s from acm4 on 2026-12-05), `registry.docker.ir` (~1.5 MB/s),
`docker.arvancloud.ir` (only images it already has: MariaDB, SeaweedFS, not ours). All returned exactly
our digests; the images are pinned by digest, so a mirror cannot change them unnoticed. The mirrors
are behind AUT's login portal like everything else: log the VMs in first, and out again afterwards (README,
"Notes for running it"). Use at most two VMs at a time alongside the operator’s device. Log them out after downloads.

To use GHCR instead (e.g. if the mirror fails), point the image variables at the `ghcr.io` names
and digests. While those packages are private, give `domjudge_registry_username` and
`domjudge_registry_password` (a token that can read packages) from a Vault file,
`-e @/secure/path/vault.yml --ask-vault-pass`; the role logs in before pulling (credentials end up
in `/root/.docker/config.json` on each VM).

## Placement

| Host | Runs |
| --- | --- |
| vm.acm1 | DOMserver at `https://198.18.130.11/`, MariaDB (no host port), backups |
| vm.acm2-4 | three judgedaemons each, on CPUs 1, 2 and 3 |
| vm.acm5 | nothing from DOMjudge (control VM; it has the 50 GB disk) |

The VMs run on different physical CPUs: acm2 and acm3 on Xeon E5-2687W v4 (3.0 GHz), acm4 on
E5-2690 v4 (2.6 GHz), acm1 and acm5 on Xeon Gold 6148 (2.4 GHz). By base clock acm4 looked slower, but a
single-thread probe on 2026-12-10 put it level with acm2 and acm3 (within 3%; both turbo to 3.5 GHz) and the
Gold 6148 about 9% faster ([capacity.md](capacity.md)). Confirm with the jury's solutions timed on every
judgehost before the contest; never judge on the Gold 6148 (it also has AVX-512, the others not). Keep each guest at four vCPUs and leave CPU 0 available for housekeeping.
See the [nine-worker rehearsal](readiness.md).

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
* Sets `isolcpus=1,2,3` on the kernel command line (`domjudge_isolate_cpus`), as DOMjudge recommends:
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

Every client uses verified HTTPS on 443. The proxy uses the host network to reach the
HTTP backend published on loopback. See [HTTPS](#https).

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
| Java | OpenJDK 21.0.8 | `javac -encoding UTF-8 -sourcepath . -d .` | `-XX:+UseSerialGC -Xss64m -Xms/-Xmx` = memory limit minus 128 MiB |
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
  chroot under `/usr/local/lib` (moved there when a worker starts) with `pypy3` on its PATH; Ubuntu's PyPy 3.9 is no longer installed. Kotlin 1.9.24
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
9.0.3's, ACPC source `135beadb`):

| Script | SHA-256 |
| --- | --- |
| `judge/compile.sh` | `5355e83e19d9274a67cbff3b242c66f544d3a82bd07bf67ef0d4895b8b2b426d` |
| `sql/files/defaultdata/c/run` (ACPC) | `3f3884ea88f289eda745b8cbdef39d5ff823243be9c040f3fceb00b9f87d85e5` |
| `sql/files/defaultdata/cpp/run` (ACPC) | `213c2e84e4598561cc18d68dd026fcf0a02d1911ba94c2e55e4f7ba6d6bb757f` |
| `sql/files/defaultdata/java_javac/run` | `30154689edf06de1283c2f75f4df7a30fca9a30fb6ae25eb254a66f0cbadaf54` |
| `sql/files/defaultdata/java_javac_detect/run` | `18df43a2f3b87a70f80b400852182cc42e2360f0e2d2f9f2429af7dc1f46b269` |
| `sql/files/defaultdata/py3/run` | `c93fe35ed64cf895e735478e6b7dd8140bef3df65659dd33a6f27fa9c78a7c74` |
| `sql/files/defaultdata/kt/run` | `b366e8b3e1295f1e092414f7c7516d8e43511f8b2031bbd7f3e5561010bf3741` |

Kotlin is enabled for submission and detects its main class like Java. The Ansible deployment
reconciles all five compile bundles with the archives in the running, pinned DOMserver image.
It only uploads mismatched bundles. It then verifies the worker toolchain and applies the
contest language policy through the admin API, including when reusing an existing database.

Every deployment writes `/opt/domjudge-compose/versions.txt` on each VM:

* acm1: image references and IDs, and every active compile script's DOMjudge MD5 and the SHA-256
  of each of its files as stored in the database (so edits made in the jury interface show).
* acm2-4: image references and IDs, `compile.sh`'s SHA-256, the chroot's package list and
  `--version` of gcc, g++, gcc-14, g++-14, javac, java, python3, pypy3 and kotlinc inside the chroot.

```sh
sudo cat /opt/domjudge-compose/versions.txt
cd /opt/domjudge-compose
sudo ./versions.sh acm-domjudge judgehost   # on acm2-4
sudo ./versions.sh acm-domjudge server      # on acm1
```

## Full VM reapply

The December 19 reapply completed on all five campus VMs. Follow the [operations checklist](readiness.md) for a future rollout.
Use the PKI vault and separate become credentials. Keep inventory in test stage. Check the
SSH change separately with `--limit` on one VM and verify fresh access. Preview all plays.
Stage the exact pinned images first. This change closes the old worker HTTP endpoint.
Schedule downtime and drain and stop the old workers before applying the server changes.

1. Copy and verify a backup using `playbooks/domjudge-backup.yml`. Rehearse restoring it.
   A database reset requires a separate decision. The full Ansible deployment reconciles the
   existing database’s compile bundles and records their active hashes.
2. Run `playbooks/site.yml` and allow serial reboots on acm2–4 with
   `-e domjudge_allow_reboot=true` to activate CPU isolation. A normal reapply never wipes
   the database. Restart the judgehosts after any out-of-band CA change.
3. Run `playbooks/monitoring.yml` separately. Confirm all nine poll ages and real assigned runs.
   Use `playbooks/domjudge-smoke.yml` to test five languages and the configuration checker.
   Check the 10-second team-page refresh, login, printing and recovery on the actual images.

### Contest configuration

The full server role applies the inventory policy alongside printing, xheaders and parallel
judging. Each worker uses a single isolated CPU. Idle workers can share test cases when
other submissions are no longer waiting. Lazy evaluation stops on a decisive failure.
Compare both modes with the same workload.

Scoring uses minutes and a 20-minute wrong-answer penalty, with no compile penalty or
manual verification step. Review with the jury before enabling a real contest. Ranking,
pending submissions, affiliations, problem columns and limits are visible. Compiler messages
are shown on compile errors. Teams can recover their own submitted sources, which makes account
isolation important. Sample diffs, late results, post-freeze balloon notifications, IP auto-login,
Adminer and untrusted external certificates remain off. A poll warning at 30 seconds and
critical state at 60 seconds complement the independent Prometheus check.

The full DOMjudge deployment runs `playbooks/domjudge-language-versions.yml` after starting the
workers. The play reconciles the database’s compile bundles, runs version probes inside every
worker’s submission chroot and publishes the agreed results before enabling the team page.
The C and C++ commands explicitly probe GCC 14. A host-limited deployment publishes versions
only when all judgehosts are included. The standalone play checks or reapplies the same policy
against a running fleet without submitting solutions or restarting containers. It needs the
PKI vault and SSH sudo access to the DOMserver and judgehosts.

```sh
ansible-playbook playbooks/domjudge-language-versions.yml --ask-become-pass --vault-id acpc-pki@prompt --check --diff
ansible-playbook playbooks/domjudge-language-versions.yml --ask-become-pass --vault-id acpc-pki@prompt
```

The existing judge had disabled new worker activation, ranking, pending items, affiliations, problem
columns and limits on the team page. The contest profile restores those settings. Country flags
and the extra public statistics charts are explicitly off in the contest profile.
A settings-only update preserves unrelated checkboxes and the additional login methods.

The two-GiB default memory limit applies when the problem does not supply a limit. Set each
contest problem's limit deliberately and test Java and Kotlin at the smallest one. The wrappers
reserve 128 MiB for JVM and stack before allocating the heap. The submission defaults cap total
source at 256 KiB and output at 8 MiB. Check the source cap with multipart submissions and the
output cap with jury solutions and graders before importing the final set. Leave the default
verdict priorities and comparison scripts in place unless a problem explicitly needs a validator.
Reassess the five-hour MariaDB write and disk headroom with the final problem data and avoid changing
commit durability while the system is judging.

## Preview and deployment

From the repository root:

```sh
.venv/bin/ansible-playbook playbooks/domjudge.yml --syntax-check
.venv/bin/python -m unittest discover -s tests -v
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --vault-id acpc-pki@prompt --check --diff
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --vault-id acpc-pki@prompt
# when no contest is running, to activate isolcpus:
.venv/bin/ansible-playbook playbooks/domjudge.yml --ask-become-pass --vault-id acpc-pki@prompt -e domjudge_allow_reboot=true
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
.venv/bin/ansible-playbook playbooks/domjudge-parallel.yml --ask-become-pass --vault-id acpc-pki@prompt --check --diff
.venv/bin/ansible-playbook playbooks/domjudge-parallel.yml --ask-become-pass --vault-id acpc-pki@prompt
```

For a sequential comparison or rollback, append `-e domjudge_enable_parallel_judging=false`.
Set the variable in inventory to keep that override across deployments.

The full server deployment manages this option alongside printing and login methods
when the admin vault is present. DOMjudge 9.0.3 clears omitted checkboxes and login
methods on a configuration PUT. Both paths preserve the current values of those
fields unless explicitly managed. Review any settings cleared by earlier deployments
in the jury interface. The role cannot infer their earlier values.

## HTTPS

The nginx TLS container listens on the inventory address at port 443 and reaches DOMserver
through `127.0.0.1:8080`. The old deployment exposed port 80. The new one publishes no
HTTP port on a campus address. Verify this from a second host after deployment.
Contestant nginx listens only on loopback and checks the name `judge.acpc.internal`
against the ACPC CA before forwarding requests. It communicates the original browser
scheme and port. The proxy leaves streaming event feeds unbuffered.

Admin, monitoring and smoke-test calls trust the ACPC CA. The judgehost mounts the CA
read-only at the worker container's system bundle path, outside the submission chroot.
This intentionally restricts that bundle to the contest CA. Verify PHP cURL in the running
worker, including rejection of an untrusted peer. The CA is never installed system-wide on
the VM. The controller reads the CA from the adjacent private acpc-pki checkout when importing.
The server role checks address, certificate lifetime and HTTPS reachability.

The existing certificates are in the adjacent private acpc-pki checkout. Follow its README
for renewal and `pki.sh check`. Use `--vault-id acpc-pki@prompt` for the PKI and separate
become credentials. An acm1 certificate renewal under the same CA and address needs a server
reapply only after the release transition is complete. A CA change also needs updates to the
workers, control services, monitoring, controller trust and all contestant sticks.
An address change requires checking the certificate names, inventory and image firewall.

## Credentials

The DOMserver generates the initial admin password and the judgehost API credential. Ansible reads
the judgehost credential over SSH, checks it, and installs it root-only on each judgehost; secret
tasks hide their output and diffs. The initial container password is for bootstrap only.
The role configures the value in `domjudge-admin.vault` from acpc-pki. Use
`ansible-vault view --vault-id acpc-pki@prompt domjudge-admin.vault` there if needed.
If the judgehost API password is changed in the interface, update
`restapi.secret` on the server or pass `domjudge_judgehost_password` from a Vault file; a changed
worker secret recreates the containers. Rotating a database password means changing the MariaDB
account and the secret file together. Keep the DOMserver startup logs private. They can contain credentials.

```sh
cd /opt/domjudge-compose
sudo docker compose ps
```

`playbooks/domjudge-smoke.yml` submits "Hello world!" in every language to the demo contest (as the
admin, for a demo team) and requires all accepted; the C one uses `constexpr` (C23), the C++ one
`std::println` (C++23, GCC 14), the Python one `match` (Python 3.10+), so it also checks the World Finals 2026
flags and versions. Kotlin gives no main class. The play also calls the configuration checker.
Warnings require review and errors fail the play. The December 5 test used the older toolchain.
The release passed this test in all five languages on December 19.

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
* `deployment.tar.gz`: the current Compose project, image references, TLS material and, when configured, the print command and its credentials,
* `SHA256SUMS`.

The backup job serializes timer and operator requests with a lock, tests each gzip file,
and renames its hidden staging directory on success. Controller fetches verify checksums for every archive and recheck the SQL, configuration and
credential gzip streams. Keep the workstation copy on encrypted storage. Only an isolated restore drill proves that the database is usable. Test cases are stored in the database, so dumps grow with the problem set: check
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

For an isolated restore, copy the verified archives to a private, executable directory. Use a new
Compose project and a fresh named database volume with the archived image pins. Give it its own
Docker bridge and publish no ports. The legacy DOMserver startup script needs a gateway on that
bridge to generate its nginx configuration. Restore `secrets/` and extract `domserver-etc.tar.gz`
with its original owners and modes. Start MariaDB, import the dump, start DOMserver, and check
the admin login and standings from inside the container. A temporary host directory mounted
with `noexec` prevents DOMserver's credential startup scripts from running.

The December 19 drill restored the old test database from the workstation copy on acm1. SQL import
and application startup took 27 seconds with the matching images already cached. It recovered
one contest, three teams, three problems, 309 submissions and 309 judging records. The restored
admin login and scoreboard worked. That timing excludes replacing a VM, retrieving uncached
images, pointing clients at a replacement and putting the workers back into service.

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

The recovery and PCH plays use the inventory daemon IDs. **Before the nine-worker rollout**
append `-e '{"domjudge_daemon_ids":[1,2]}'` on hosts still running two workers. During the
transition limit each invocation to hosts with the same layout. Recovery queries verified
HTTPS from the controller using the public CA, so the prior workers need no new CA file
just for recovery. The controller must be on the campus network.

Inspect the queue and poll ages first. On an idle VM with no in-progress judging, preview and
restart only registered, enabled workers with a poll age above 120 seconds. Always specify the
affected host. This uses the installed containers and existing credentials. It waits for a new
server-side poll after each restart. The recovery play checks poll age and enablement. Its operator must check active assignments before running it.

```sh
ansible-playbook playbooks/domjudge-recover.yml --limit vm.acm4 --ask-become-pass --check --diff
ansible-playbook playbooks/domjudge-recover.yml --limit vm.acm4 --ask-become-pass
```

Check for fresh polls in Grafana, then confirm assigned runs with
`ansible-playbook tools/capacity/domserver_status.yml --limit vm.acm1 --ask-become-pass` after
test submissions. The normal deployment also checks poll freshness.

## Precompiled C++ header

Since 2026-12-13 the role builds or verifies `bits/stdc++.h.gch` inside every judgehost's
`/chroot/domjudge` after Compose starts. The deployed release uses g++-14 with GNU C++23.
Images before `9.0.2-acpc.3` used g++ 13 with GNU C++20. Both use the matching `-g -O2 -static` settings. The script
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
