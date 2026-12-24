# The control VM (vm.acm5): backups, printing, ACPC's API server

The control VM hosts restic's rest-server for team backups,
ACPC's API server for the PCs' records and the print job list, all over
HTTPS with vm.acm5's certificate from ACPC's CA (aut-icpc/acpc-pki `control.crt`:
`backup.acpc.internal`, `api.acpc.internal` and the VM's address). **Deployed 2026-12-09**; the first
run removed the stand-in S3 server (SeaweedFS) and the stand-in print queues.

**SSH to the PCs** uses acm5 as the jump host. The private key stays in the controller's
agent. The playbook uses ProxyJump and checks host keys. The live image regenerates its host
key on each boot. The PC shares only its public Ed25519 host key through authenticated HTTPS
boot and heartbeat reports. Team credentials cannot set this field. `sudo acpc-pcs --known-hosts`
returns the latest key per MAC when the observed IPv4 peer matches a reported address and is
unambiguous. The default freshness window is 12 minutes. The controller checks keys against
a temporary file for that push, then removes it. No SSH agent forwarding to acm5 is required.
The report key is shared, so possession of a stick remains privileged. PCs without a fresh
key still have the automatic signed fetch path. Check their versions after the next heartbeat.

`playbooks/control.yml` (also run by `site.yml`) sets up group `control` (vm.acm5, the VM with the
50 GB disk). It needs acpc-pki's vault password for the certificate's key (`--vault-id acpc-pki@FILE`):

```sh
.venv/bin/ansible-playbook playbooks/control.yml --ask-become-pass --vault-id acpc-pki@prompt
.venv/bin/ansible-playbook playbooks/control.yml ... --tags backup     # or print, api
```

The control certificate already exists in acpc-pki. On renewal, apply both backup and API
roles, then monitoring for Grafana. Both service checks use the ACPC CA at
`/etc/acpc-backup/ca.crt`. A changed certificate or key also restarts a running API so its
systemd credentials refresh. Run the full control play once before using individual tags.

## A contest day: `playbooks/contest-day.yml`

**Changing days deletes all team backups and forces logout.** Run only between sessions.

**For the existing contest teams, use `-e match_existing_teams=true` on every preview,
apply and retry.** Include the PKI vault on the preview too. The normal bulk import
uses login-based IDs and can create duplicate teams or clear existing affiliations.
To change logins or seats while retaining the same teams, run the following from this checkout.
Set `roster` to the verified private directory and `image` to the release running in the lab.
Review the preview and replace VERSION with the exact version it reports before applying.

```sh
ansible-playbook playbooks/contest-day.yml --tags servers --check --diff -e match_existing_teams=true -e team_list="$roster" -e expected_image="$image" --ask-become-pass --vault-id acpc-pki@prompt
ansible-playbook playbooks/contest-day.yml --tags servers -e match_existing_teams=true -e team_list="$roster" -e expected_image="$image" -e confirm_roster=VERSION --ask-become-pass --vault-id acpc-pki@prompt
```

This mode requires one exact live team display name per roster entry, a visible affiliated
participant and one enabled team-only account. It changes seats where needed, retains the
live organization and updates logins and passwords by existing user ID. It leaves unmatched
records alone. Review those separately. If a name changes, reconcile it in DOMjudge first.
The play checks IDs, affiliations, logins, seats and counts before rotating backups.
An interrupted run can leave some logins updated. Retry the same verified directory with
the same option. Check the served list and signature and verify PC heartbeats after publication.

### Fresh team import

Prepare a private signed directory with the matching image checkout and `live/team-list.py make`.
The same tool's `check DIR` validates the signature, names, UIDs, seats, password hashes,
derived tokens and DOMjudge imports. Preview from this repository:

```sh
roster=../icpc-image/build/teams/VERSION
ansible-playbook playbooks/contest-day.yml --tags servers --check -e team_list="$roster" --ask-become-pass
```

Replace VERSION in both commands with the selected directory name and IMAGE with the full
release version. Review the count, the active roster, the backup version and the impact. Publish once, then push any missed PCs:

```sh
../acpc-pki/pki.sh ssh-add ansible-root -t 8h
ansible-playbook playbooks/contest-day.yml -e team_list="$roster" -e confirm_roster=VERSION -e expected_image=IMAGE --ask-become-pass --vault-id acpc-pki@prompt
ansible-playbook playbooks/contest-day.yml --tags pcs -e team_list="$roster" --ask-become-pass
```

The `servers` and `domjudge` tags each include the entire server operation. Do not use either
to load a benchmark roster into an active contest. The playbook rejects older or conflicting
timestamps, requires the exact new version, and refuses server changes in contest stage.
Only the already published digest can be pushed with `--tags pcs`. PCs verify signatures
and require a later timestamp. The heartbeat also picks up changes within about five minutes.

1. For a fresh roster, import teams then accounts over verified HTTPS. Stop on failure before touching backups.
   Disable obsolete accounts separately. The import does not delete them. **It clears every team's
   affiliation** (the roster carries none), so set affiliations after the last import of the day and
   again after any later one.
2. Reload the backup server, rechecking the version before any purge. Publish the signed list,
   restart the API and check health. An identical version keeps backups.
   A team filesystem that cannot be mounted is named and skipped: its image may be that team's only server
   copy, so it is not made again by itself. The other teams' backups go on.
3. Push through the control VM. Verify all desk, team, image and roster columns with `sudo acpc-pcs`.
   Give `expected_image` on every run: without it `acpc-pcs` cannot tell PCs on another image, and says so.

The services do not share a transaction. A failed account import can leave updated teams in
DOMjudge. A failure after the purge can leave rest-server stopped or PCs on the previous list.
Keep teams out, inspect server state, fix the failure, and rerun the same verified directory.
acm5 holds `/run/acpc-contest-day.lock` from the first roster read until publication
and API reload finish. Manual purge uses the same lock. If a controller disconnects,
inspect the published roster, backup version and service state. After confirming no
roster change is still running, remove the stale empty lock directory and retry the
same verified bundle.

Never generate another version just to retry. Once verified, set `deployment_stage: contest` and update its note in inventory. Apply the
dedicated settings tag to persist that lock on acm5 without restarting services. Rehearse this sequence with disposable data first.

```sh
ansible-playbook playbooks/control.yml --tags roster_lock --ask-become-pass
```

Also stop the automatic package updates on all five VMs. An unattended upgrade that restarts networking
during the contest is the suspected cause of the [acm4 incident](acm4-incident.md):

```sh
ansible-playbook playbooks/site.yml --tags maintenance --ask-become-pass
```

Then `systemctl is-enabled apt-daily.timer apt-daily-upgrade.timer` must print `disabled` twice on each VM.
To stop them earlier, without locking the roster, add `-e deployment_stage=contest` to this one command (done
December 22, 2026). Until the inventory itself says `contest`, a full `site.yml` run or this tag without
that variable turns them on again.

Disable the test accounts in DOMjudge (`demo`, `team01`, `acpcperf01`–`70`; done December 22, 2026). Their
submissions stay. Before a load rehearsal, enable them again with `-e accounts_enabled=true`:

```sh
ansible-playbook playbooks/domjudge-disable-accounts.yml --vault-id acpc-pki@prompt --check
ansible-playbook playbooks/domjudge-disable-accounts.yml --vault-id acpc-pki@prompt
```

Check that `sudo acpc-backup-admin preflight` now refuses changes. The controller also enforces
the contest lock. For a different day, return the inventory to test stage **between sessions**
and reapply the same settings tag before the next preview. Never work around the lock with an
extra variable on a live contest.

## Map physical desks

On acm5 run `sudo acpc-pcs --walk` and walk the lab with the terminal open. Enter one line
such as `A1B2C3 R01-D01` per PC, using the login screen's six hex digits. A blank line ends
the session. One-off commands are `sudo acpc-pcs --assign A1B2C3 R01-D01` and
`sudo acpc-pcs --unassign A1B2C3`. Write desks like the roster's seats (`R01-D01`): `acpc-pcs`
then warns about a team logged in at another desk than its seat.

**The PC need not be online** and need not ever have reported. Its desk is saved under the six digits
and shown from its first report on. Until then `acpc-pcs` lists it as `waiting`, at the end of
the walk too: once all PCs are online, whatever still waits is a typo (`--unassign` it) or a PC
without network. If two PCs share the six digits, neither gets the desk: use the full MAC from
`acpc-record id` on the PC (it needs a network connection). The login screen shows the digits only on
a PC with exactly one Ethernet adapter.

The local staff command updates `/var/lib/acpc-api/locations.json` atomically and refuses
duplicate desks. Keep a private copy with the setup records. A copy put back by hand must be valid JSON and
readable by the API's user: with a map it cannot use, the API keeps recording without desks and
`acpc-pcs` says why. The API stamps new records with
the desk known then. The live table always uses the current mapping. A team's roster location
is separate. Reassigning hardware never changes passwords, print destinations or backups.

## Backups: restic's rest-server (role `backup_server`)

`/usr/local/bin/rest-server` 0.15.0 (from its GitHub release, checked against the published sha256,
downloaded on the controller into `.cache/` and copied over), run as user `rest-server` by
`rest-server.service` on `https://<acm5>:8443` (the image's `backup_url`), with `--private-repos` (a team
reaches only `/<team>/`) and `--htpasswd-file /etc/acpc-backup/htpasswd`. No `--append-only`: the PCs
prune their teams' repositories.

* **One XFS filesystem per team:** `images/<team>.xfs` (sparse, `backup_team_mb` = 512 MiB) loop-mounted
  at `data/<team>` under `/srv/acpc-backup` by `acpc-backup-mounts.service`. rest-server's own `--max-size`
  counts all teams together; here a full filesystem stops only its own team, and rest-server answers
  `507 Insufficient Storage`. Seventy full filesystems use 35 GiB. Measure free space on the 50 GB disk with monitoring, print jobs, images and the OS included. XFS, not ext4: ext4's
  root-owned `lost+found` would sit inside every repository.
* **No password here:** the PCs log in with `HMAC-SHA256(password, "acpc-server-auth")`, and the server
  keeps only its bcrypt hash. The repositories are encrypted with the password itself, so whoever runs
  this VM cannot read them.
* `sudo acpc-backup-admin status` shows each team's use; `purge VERSION` is destructive, requires the current version and is disabled in contest stage.
* To test first: `tests/restic-full-test.sh` in the image's repository (restic against a full server, in
  podman). Then a load test (every team backing up every 2 minutes).

## Printing: a job list for the print person (role `acpc_api`; deployed 2026-12-10)

The printer is on no network (it has wifi, but is not on the university's), so no server can send it
anything: **a person prints by hand** from a PC on the network that the printer is attached to (decided
2026-12-10; the held CUPS queue of 2026-12-08 assumed a reachable printer and is removed by role `printing`).

1. Teams print as before: the team page's Print tab (UTF-8 source/text files and PDF files up to 5 MiB),
   or the contestant image's `printfile` CLI for UTF-8 source/text files (DOMjudge's API,
   `POST /api/v4/printing/team`).
2. DOMjudge's `print_command` is `acpc-print` (`roles/printing/files/acpc-print`, bind-mounted read-only into
   the domserver container at `/opt/acpc-print`, with `acpc-print.conf` and ACPC's CA): it posts the file to
   acpc-api on this VM (`POST /v1/print`, HTTPS, user `acpc-print` with the print key). For UTF-8 text/code,
   acpc-api stores the source (for the line-numbered HTML print view) and an A4 PDF copy; for uploaded PDFs,
   acpc-api validates and counts pages with `pdfinfo` and stores the PDF intact. Both count against the team's
   page limit and are kept in `/var/lib/acpc-api/print/` (`/var/lib/private/acpc-api/print/` on disk).
   Non-UTF-8 non-PDF binaries are refused cleanly. The team sees DOMjudge's message: queued, how many pages,
   or why not.
3. **The print person** opens `https://<acm5>:8631/print` in a browser and logs in as `icpcadmin` with
   the value of `icpcadmin_password` from the private image settings. This credential also grants PC sudo.
   Verify the certificate against the ACPC CA before entering it. The queue lists jobs newest first with
   All/Pending/Printed tabs, team/seat filtering, pagination, and 10-second auto-refresh (paused while
   typing in the filter box). Clicking **Print** opens the printable source view (or embedded PDF view) and
   triggers the browser print dialog, automatically marking the job **Printed** when the dialog closes;
   **Mark pending** / **Mark printed** toggle status manually and **Reprint** prints again.

* **Page limit:** 100 pages per team in any 24 hours (`acpc_api_print_page_limit`, `acpc_api_print_period`),
  counted by acpc-api; a job that would pass it is refused whole and the team is told how many pages it has
  used.
* **The print key** (`acpc-pki/print-key.vault`, vault ID `acpc-pki`): a random secret only DOMjudge's
  `acpc-print` and acpc-api use to authenticate jobs. Use the existing encrypted file.
  A rotation must update both roles together. Removing a local vault file is not a revocation.
* **Who reaches it:** the contest network, the DOMjudge server and `acpc_api_print_allow_from` (UFW, when
  active); the print PC's network if it differs.
* Tests: `tests/test_acpc_api.py` (`PrintTests`: the PDF, the page, the limit, who may print).

## API server: boot, login and heartbeat records (role `acpc_api`)

`acpc-api` is the server of the contestant image's API (its `docs/acpc-api.md`), a single Python program
(the standard library and python3-bcrypt) in `/usr/local/sbin/acpc-api`, run by systemd as
`acpc-api.service` with a throwaway user (`DynamicUser`) on `https://<acm5>:8631` (the image's
`api_endpoint`). `ufw` lets the contest network in when `ufw` is active.

* **Authentication:** HTTP Basic over TLS. `acpc-pc` and the PCs' key for boots and heartbeats (the server
  keeps its bcrypt hash in `/etc/acpc-api/config.json`, from the image's `pc_report_key`); a team's name and
  token for its logins, checked against rest-server's passwords file. Each only on its own paths. A
  repeated `Idempotency-Key` is recorded once.
* **The team list:** `GET /v1/teamlist` (the PCs' key) gives `/etc/acpc-api/teams.json` and its signature
  `teams.json.sig` byte for byte (base64 in JSON), as contest-day.yml copied them; replies to boots and
  heartbeats carry `teams_version`. Without a signature nothing is served.
* **Records:** `/var/lib/acpc-api/records.jsonl`, one JSON object per line: `kind` (`boot`, `heartbeat`,
  `login`), `event`, `team`, `location` (roster seat), `desk` (physical PC), `machine` (MAC), `peer` (the address the request came from),
  `addresses`, `version` (image), `teams_version`, `clock` (chrony synchronised, offset), `cache`/`clone`
  (the disk copy), `pcdata`, `boot_id`, `time`, optional `ssh_host_key` and heartbeat `health`. Kept until removed by hand.
* **Staff:** `sudo acpc-pcs` lists the PCs: address, when last heard (heartbeats every 5 minutes), time
  since boot, the team at it and its seat, the clock, the disk copy, image and team list versions; with
  warnings for a PC on another image or list than expected, silent for 12 minutes, with its clock
  unsynchronised or its copy incomplete, a team on two PCs, two PCs with one address, a PC started from the
  staff menu (it skipped the start-up checks: restart it before a team uses it). `--ips` gives only
  the addresses, `--since 2h` only recent ones, `--log 50` the last boot and login records.
* **Backup states** in those warnings: `restore_failed` (the team's earlier work could not be read, new work is
  only on this PC: keep it on and see the image's design.md, "Recovery after an error"), `backup_failed`
  (new work is saved nowhere), `restore_degraded` (only one of the two copies can be used), `stale` (no
  backup run for 6 minutes), `pending` (not on the server yet). Images from December 24 on also report
  `restore_failed`, `backup_failed` and `pending` after the team has logged out. **Look here before a team
  leaves a PC for another one and before a PC is switched off or cleaned.**
* **Tests:** `tests/test_acpc_api.py` runs the server in-process (plain HTTP) and the image's
  `acpc-record` against it, when the image's repository is next to this one (`ACPC_IMAGE_DIR`).


## December 19 rehearsal evidence

Twelve jobs from distinct disposable teams, including plain text, reached the live manual
queue. Staff-authenticated requests retrieved valid PDFs and marked them done. A request
over the configured page quota was refused. The workstation had already verified a live
restic backup and byte-for-byte restore with the contestant restic version.

A separate loopback rest-server instance on acm5 exercised 70 independent TLS repositories
while judging load ran. All 70 initial and all 70 incremental backups passed. With a
24-client limit, their p95 durations were 1.34 seconds for staggered initial backups and
2.34 seconds for the incremental burst. Seven read-data checks and restores passed with
matching source files. The loopback instance used separate test storage and was removed
afterward.

The three-team test roster and its existing repositories were archived off acm5 and retained.
The signed 70-team bundle was previewed and the live roster lock refused changes in contest
stage while the backup service stayed up. The control server was then returned to test stage.
