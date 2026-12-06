# The control VM (vm.acm5): stand-in S3 and print servers, ACPC's API server

**NOT FINAL.** These two exist so the contestant image can be tested against real servers and its
work wrapped up (2026-12-05). Both need a proper choice, setup and tests before a contest.

**SSH into the contest PCs** goes through this VM (decided 2026-12-06): the contestant image's firewall
lets SSH in only from here, and root on the PCs takes only the `ansible-root` key from aut-icpc/acpc-pki.
Log in here with your agent forwarded (`ssh -A`) and the key loaded (`acpc-pki/pki.sh ssh-add
ansible-root -t 8h` on your own machine); the key itself never goes onto this VM. Anyone with root here
can reach every PC's sshd while the contest runs, so keep this VM's own access tight.

`playbooks/control.yml` (also run by `site.yml`) sets up group `control` (vm.acm5, the VM with the
50 GB disk):

```sh
.venv/bin/ansible-playbook playbooks/control.yml --ask-become-pass --check --diff
.venv/bin/ansible-playbook playbooks/control.yml --ask-become-pass
.venv/bin/ansible-playbook playbooks/control.yml --ask-become-pass --tags s3     # or print
```

## S3: SeaweedFS (role `s3_dummy`)

For the contestant image's team logins and backups (icpc-image README "Next build": one S3 user per
team, its name and password; backups under `<bucket>/<team>/`).

* `chrislusf/seaweedfs:4.56` pinned by digest, one container (`weed server` with S3), Compose project
  `/opt/acpc-s3`, data in the volume `acpc-s3_data`. S3 at `http://198.18.130.15:8333`, bucket
  `acpc-backup` (the image's `s3_bucket`).
* Identities from the contestant image's `ansible/teams.yml` (gitignored there): give its path with
  `-e s3_dummy_teams_file=PATH` or `ACPC_TEAMS_FILE=PATH`; by default `../icpc-image/ansible/teams.yml`
  next to this repository. Each team: access key = name, secret = password, may read and write
  `acpc-backup/<team>/*` only. Plus an admin key generated once on the VM
  (`/opt/acpc-s3/secrets`, root only). A changed team list recreates the container.
* MinIO, which the image's own test script (`live/minio.sh`) uses, is no longer on Docker Hub (its
  open-source server is archived), so it cannot come through ArvanCloud's mirror.

Tested 2026-12-05 with the image's three test teams: login with name and password (200), wrong
password (403), write, read and delete in the team's own folder, writing into or reading another team's
folder refused (403), and the `Date` header the image sets its clock from.

Not final, known gaps:

* SeaweedFS checks List against the bucket only: a team can list **other teams' object names**
  (not read them; the backups are also encrypted with each team's password).
* One server, one disk, no backup of the backups, no monitoring, no load test with every team
  uploading every 2 minutes, no TLS.
* The choice of server is open (SeaweedFS, Garage, versitygw, RustFS, ...; icpc-image README
  "Deferred").

In the image: `s3_endpoint: http://198.18.130.15:8333` (icpc-image `ansible/group_vars/all.yml`).

## Printing: CUPS to PDF (role `print_dummy`)

* Ubuntu's `cups` and `printer-driver-cups-pdf` on the VM itself (no `cups-browsed`; browsing and
  printer announcements off, so it is quiet on the network). Queue `acpc-dummy` at
  `ipp://198.18.130.15:631/printers/acpc-dummy`, open to 198.18.0.0/16; jobs become PDF files in
  `/var/spool/cups-pdf/` (remote jobs under `ANONYMOUS/`). No web interface; admin from localhost
  only.
* Try it from any machine with CUPS's client: `lp -h 198.18.130.15:631 -d acpc-dummy file.pdf`.

Tested 2026-12-05: a job sent from another machine came out as
`/var/spool/cups-pdf/ANONYMOUS/printtest-job_1.pdf`.

Not final: no paper, no real printers, no per-team accounting or limits, no load test. The print
design is settled (2026-12-06): an API of our own on this VM, port 8631, with the client `printfile` in the
contestant image (its `docs/acpc-api.md`). This CUPS queue is where that server will send jobs in tests;
the print part of `acpc-api` (below) is not written yet (README item 7).

## API server: boot and login records (role `acpc_api`, 2026-12-06)

`acpc-api` is the server of the contestant image's API (its `docs/acpc-api.md`): boot and login records now,
printing later (it answers `503 unavailable` to print requests until then). It is a single Python program
with only the standard library, in `/usr/local/sbin/acpc-api`, run by systemd as `acpc-api.service` with a
throwaway user (`DynamicUser`) on `http://198.18.130.15:8631` (the image's `api_endpoint`). `ufw` lets the
contest network in when `ufw` is active. `--tags api` runs only this role.

* **Settings:** `/etc/acpc-api/config.json` (root only, given to the service as a systemd credential): each
  team's password and `location` from the image's `teams.yml` (the same file as S3's), and the PCs' key
  `pc_report_key` from the image's gitignored `ansible/secrets.yml` (only that key is read; another path
  with `ACPC_IMAGE_SECRETS=PATH`). A changed team list or key restarts the service.
* **Records:** `/var/lib/acpc-api/records.jsonl`, one JSON object per line: `kind` (`boot` or `login`),
  `event` (`login` or `logout`), `team`, `location`, `machine` (MAC), `peer` (the address the request came
  from), `addresses` (what the PC reported), `version`, `boot_id`, `time`. Kept until removed by hand.
* **Staff:** `sudo acpc-pcs` lists the PCs: MAC, address, time since boot, the team logged in and its
  seat, image version, with warnings for a team logged in on two PCs or two PCs with one address.
  `sudo acpc-pcs --ips` gives only the addresses (SSH from here with the `ansible-root` key, see the top of
  this file), `--since 2h` only recent boots, `--log 50` the last records, `--json` all of it.
* **Checks:** each request's SigV4 signature (scope `acpc/api`): a team's name and password for logins,
  `acpc-pc` and the PCs' key for boots, each only on its own path; dated within 5 minutes; a repeated
  `Idempotency-Key` recorded once (keys kept an hour, also across restarts). Logs: `journalctl -u acpc-api`.
* **Tests:** `tests/test_acpc_api.py` runs the server in-process and signs with its own signer, with curl's
  `--aws-sigv4`, and with the image's `acpc-record` when the image's repository is next to this one.

Not covered: no heartbeat (nothing says a PC is still on), no TLS (records can be read on the network, not
changed), one VM.
