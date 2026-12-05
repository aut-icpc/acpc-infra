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

Current: `9.0.2-acpc.1` (plain 9.0.2, run 47526174409), from Docker Hub. Compressed sizes: domserver
174 MiB, judgehost 794 MiB, MariaDB 10.11 (pinned by digest) about 100 MiB: about 2.6 GiB to
download for acm1-4 together.

Docker Hub refuses Iranian addresses, so Docker on the VMs pulls Docker Hub images through
ArvanCloud's mirror, `https://docker.arvancloud.ir` (`docker_registry_mirrors` in role
`docker_compose`, which also turns on `live-restore` so a dockerd restart leaves the containers
running). The mirror is behind AUT's login portal like everything else: log the VMs in first.
Whether it serves every namespace or only popular images is not yet tested.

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
E5-2690 v4 (2.6 GHz), acm1 and acm5 on Xeon Gold 6148 (2.4 GHz). A submission's run time can
differ between judgehosts. Set time limits against the slowest judgehost, or judge on one CPU model
only (remove acm4 from `domjudge_judgehosts`).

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

HTTP on the private VM network. The contestant image reaches DOMjudge through its own `contest`
proxy (`contest_upstream` in the image repository), so teams never type this address. For HTTPS,
put a reverse proxy in front and set `domjudge_base_url` to its URL with a trailing slash, without
`api`. `domjudge_listen_address` binds the published port to one address; ports published by Docker
bypass UFW rules.

The VMs reach the internet only through AUT's login portal: log in first
(`./run --workflow aut-internet-login.yml`, see [running jobs](running-jobs.md)), or install the
packages and load the images from a connected machine (`docker save` / `docker load` of the exact
digest references; Compose uses `--pull missing`, so loaded images are not pulled again).

## Languages and compilers

The judgehost image's submission chroot is DOMjudge's default (`dj_make_chroot` on Ubuntu 24.04):
gcc, g++, make, the default JDK (OpenJDK 21) and PyPy3. **There is no Kotlin**, although the
contestant image has kotlinc 1.9.24 (as ICPC's World Finals image does; DOMjudge's own World Finals
setup copies kotlinc into the chroot). Only enable languages whose toolchain is in the chroot, and
compare the versions with the contestant image.

Stock compile scripts of DOMjudge 9.0.2 (tag object `525f21b2`, commit `9798a810`), to recognise
edits:

| Release script | SHA-256 |
| --- | --- |
| `judge/compile.sh` | `5355e83e19d9274a67cbff3b242c66f544d3a82bd07bf67ef0d4895b8b2b426d` |
| `sql/files/defaultdata/c/run` | `b70ba1aa3f1a857179c53f48bb1d3ce385a5017dc489182f6ab245c0bcc8ba16` |
| `sql/files/defaultdata/cpp/run` | `360e29556f2e544de22ac24b7db408584ebe9ff0c8ad55efa22dd7558df4c6cb` |
| `sql/files/defaultdata/java_javac/run` | `30154689edf06de1283c2f75f4df7a30fca9a30fb6ae25eb254a66f0cbadaf54` |
| `sql/files/defaultdata/java_javac_detect/run` | `18df43a2f3b87a70f80b400852182cc42e2360f0e2d2f9f2429af7dc1f46b269` |
| `sql/files/defaultdata/py3/run` | `c93fe35ed64cf895e735478e6b7dd8140bef3df65659dd33a6f27fa9c78a7c74` |
| `sql/files/defaultdata/kt/run` | `b366e8b3e1295f1e092414f7c7516d8e43511f8b2031bbd7f3e5561010bf3741` |

The C and C++ scripts use `-Wall -O2 -static -pipe` and no `-std` (the compiler's default); Python
3 runs on PyPy3. Every deployment writes `/opt/domjudge-compose/versions.txt` on each VM:

* acm1: image references and IDs, and every active compile script's DOMjudge MD5 and the SHA-256
  of each of its files as stored in the database (so edits made in the jury interface show).
* acm2-4: image references and IDs, `compile.sh`'s SHA-256, the chroot's package list and
  `--version` of gcc, g++, javac, java, python3 and pypy3 inside the chroot.

```sh
sudo cat /opt/domjudge-compose/versions.txt
cd /opt/domjudge-compose
sudo ./versions.sh acm-domjudge judgehost   # on acm2-4
sudo ./versions.sh acm-domjudge server      # on acm1
```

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

## Credentials

The DOMserver generates the initial admin password and the judgehost API credential. Ansible reads
the judgehost credential over SSH, checks it, and installs it root-only on each judgehost; secret
tasks hide their output and diffs. To read the admin password, on acm1:

```sh
cd /opt/domjudge-compose
sudo docker compose exec -T domserver cat /opt/domjudge/domserver/etc/initial_admin_password.secret
```

Change it after the first login. If the judgehost API password is changed in the interface, update
`restapi.secret` on the server or pass `domjudge_judgehost_password` from a Vault file; a changed
worker secret recreates the containers. Rotating a database password means changing the MariaDB
account and the secret file together. The DOMserver's startup log contains the initial credentials:
keep it private.

```sh
cd /opt/domjudge-compose
sudo docker compose ps
sudo docker compose logs --tail 100
```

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
