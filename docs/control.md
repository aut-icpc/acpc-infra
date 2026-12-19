# The control VM (vm.acm5): backups, printing, ACPC's API server

Since 2026-12-08 (the contestant image's `TODO.md` items 2-5): restic's rest-server for the teams' backups,
ACPC's API server for the PCs' records and the print job list, all over
HTTPS with vm.acm5's certificate from ACPC's CA (aut-icpc/acpc-pki `control.crt`:
`backup.acpc.internal`, `api.acpc.internal` and the VM's address). **Deployed 2026-12-09**; the first
run removed the stand-in S3 server (SeaweedFS) and the stand-in print queues.

**SSH into the contest PCs** goes through this VM (decided 2026-12-06): the contestant image's firewall
lets SSH in only from here, and root on the PCs takes only the `ansible-root` key from aut-icpc/acpc-pki.
Log in here with your agent forwarded (`ssh -A`) and the key loaded (`acpc-pki/pki.sh ssh-add
ansible-root -t 8h` on your own machine); the key itself never goes onto this VM. Anyone with root here
can reach every PC's sshd while the contest runs, so keep this VM's own access tight.

`playbooks/control.yml` (also run by `site.yml`) sets up group `control` (vm.acm5, the VM with the
50 GB disk). It needs acpc-pki's vault password for the certificate's key (`--vault-id acpc-pki@FILE`):

```sh
.venv/bin/ansible-playbook playbooks/control.yml --ask-become-pass --vault-id acpc-pki@prompt
.venv/bin/ansible-playbook playbooks/control.yml ... --tags backup     # or print, api
```

Before the first run: `./pki.sh issue control DNS:backup.acpc.internal,DNS:api.acpc.internal,IP:<acm5>` in
acpc-pki (its README).

## A contest day: `playbooks/contest-day.yml`

**Changing days deletes all team backups and forces logout.** Run only between sessions.
Prepare a private signed directory with the matching image checkout and `live/team-list.py make`.
The same tool's `check DIR` validates the signature, names, UIDs, seats, password hashes,
derived tokens and DOMjudge imports. Preview from this repository:

```sh
roster=../icpc-image/build/teams/VERSION
ansible-playbook playbooks/contest-day.yml --tags servers --check -e team_list="$roster" --ask-become-pass
```

Check the roster count, versions and impact. Replace VERSION with the selected directory name,
and IMAGE with the version displayed by the release. Publish once, then push any missed PCs:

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

1. Import teams then accounts over verified HTTPS. Stop on failure before touching backups.
   Disable obsolete accounts separately. The import does not delete them.
2. Reload the backup server, rechecking the version before any purge. Publish the signed list,
   restart the API and check health. An identical version keeps backups.
3. Push through the control VM. Verify all desk, team, image and roster columns with `sudo acpc-pcs`.

The services do not share a transaction. A failed account import can leave updated teams in
DOMjudge. A failure after the purge can leave rest-server stopped or PCs on the previous list.
Keep teams out, inspect server state, fix the failure, and rerun the same verified directory.
Never generate another version just to retry. Once verified, set the deployment stage to contest.

## Map physical desks

On acm5 run `sudo acpc-pcs --walk` and walk the lab with the terminal open. Enter one line
such as `A1B2C3 Lab 2 / 14` per PC, using the login screen's six hex digits. A blank line ends
the session. One-off commands are `sudo acpc-pcs --assign A1B2C3 "Lab 2 / 14"` and
`sudo acpc-pcs --unassign A1B2C3`. If a suffix is ambiguous use the full MAC from
`acpc-record id` on the PC. An unreported PC must first send a boot record or heartbeat.

The local staff command updates `/var/lib/acpc-api/locations.json` atomically and refuses
duplicate desks. Keep a private copy with the setup records. The API stamps new records with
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
  `507 Insufficient Storage`. 70 teams fit the 50 GB disk even when all are full. XFS, not ext4: ext4's
  root-owned `lost+found` would sit inside every repository.
* **No password here:** the PCs log in with `HMAC-SHA256(password, "acpc-server-auth")`, and the server
  keeps only its bcrypt hash. The repositories are encrypted with the password itself, so whoever runs
  this VM cannot read them.
* `sudo acpc-backup-admin status` shows each team's use; `purge` makes every filesystem anew.
* To test first: `tests/restic-full-test.sh` in the image's repository (restic against a full server, in
  podman). Then a load test (every team backing up every 2 minutes).

## Printing: a job list for the print person (role `acpc_api`; deployed 2026-12-10)

The printer is on no network (it has wifi, but is not on the university's), so no server can send it
anything: **a person prints by hand** from a PC on the network that the printer is attached to (decided
2026-12-10; the held CUPS queue of 2026-12-08 assumed a reachable printer and is removed by role `printing`).

1. Teams print as before: the team page's Print tab, or the contestant image's `printfile` (DOMjudge's API,
   `POST /api/v4/printing/team`).
2. DOMjudge's `print_command` is `acpc-print` (`roles/printing/files/acpc-print`, bind-mounted read-only into
   the domserver container at `/opt/acpc-print`, with `acpc-print.conf` and ACPC's CA): it posts the file to
   acpc-api on this VM (`POST /v1/print`, HTTPS, user `acpc-print` with the print key). acpc-api lays it out
   as an A4 PDF (Courier, the team, its seat, the file, the time and "page X of Y" on every page; characters
   outside Latin-1 print as "?"), checks the team's page limit and keeps it in `/var/lib/acpc-api/print/`
   (`/var/lib/private/acpc-api/print/` on disk). The team sees DOMjudge's message: queued, how many pages, or
   why not.
3. **The print person** opens `https://<acm5>:8631/print` in a browser and logs in as `icpcadmin` with
   icpcadmin's password (the user's choice: the same password is sudo on every contest PC). The browser warns
   about the certificate (ACPC's CA is not in it; clicking through is the user's choice, 2026-12-10). The
   page lists new jobs oldest first (team, seat, file, pages) and refreshes every 10 seconds: open a job's
   PDF, print it (Ctrl+P), press Done. Done jobs stay listed (the last 50) for reprints.

* **Page limit:** 100 pages per team in any 24 hours (`acpc_api_print_page_limit`, `acpc_api_print_period`),
  counted by acpc-api; a job that would pass it is refused whole and the team is told how many pages it has
  used.
* **The print key** (`acpc-pki/print-key.vault`, vault ID `acpc-pki`): a random secret only DOMjudge's
  `acpc-print` and acpc-api's bcrypt hash know. Without the file both roles leave printing off. Make it once:

  ```sh
  cd ../acpc-pki && head -c 32 /dev/urandom | base64 | tr -d '\n' > /tmp/k && \
    ansible-vault encrypt --vault-id acpc-pki@/tmp/acpc-pki-pass --output print-key.vault /tmp/k && rm /tmp/k
  ```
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
  `login`), `event`, `team`, `location`, `machine` (MAC), `peer` (the address the request came from),
  `addresses`, `version` (image), `teams_version`, `clock` (chrony synchronised, offset), `cache`/`clone`
  (the disk copy), `pcdata`, `boot_id`, `time`. Kept until removed by hand.
* **Staff:** `sudo acpc-pcs` lists the PCs: address, when last heard (heartbeats every 5 minutes), time
  since boot, the team at it and its seat, the clock, the disk copy, image and team list versions; with
  warnings for a PC on another image or list than expected, silent for 12 minutes, with its clock
  unsynchronised or its copy incomplete, a team on two PCs, two PCs with one address. `--ips` gives only
  the addresses, `--since 2h` only recent ones, `--log 50` the last boot and login records.
* **Tests:** `tests/test_acpc_api.py` runs the server in-process (plain HTTP) and the image's
  `acpc-record` against it, when the image's repository is next to this one (`ACPC_IMAGE_DIR`).
