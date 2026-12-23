# ACPC 2026 operations checklist

December 18 decision. Use the existing five guests, three workers on each of acm2–4 and parallel judging.
Keep the deployment in **test** until the rehearsals pass. The December 19 rollout preserved the demo
database and brought up nine workers on the published release. The TLS migration, CPU isolation,
compiler scripts, five-language smoke tests and Grafana health were verified on campus. Ansible
applies a release-scoped fix for PyPy's runtime location and for the team page's refresh.
The workstation backup and timed restore are documented in [DOMjudge operations](domjudge.md#backups).

## This week · rollout on the university network

- [ ] Record running digests, database compile scripts, enabled languages, config, free disk space,
  polls, queue and clocks. Verify console access, backups and rollbacks before connectivity changes.
  Patch in a maintenance window and confirm polls afterward. Apply `playbooks/site.yml --tags maintenance`
  at the contest-stage transition to stop the apt update timers on all five VMs. After returning to
  test stage, reapply that tag to resume scheduled maintenance.
- [ ] Run `playbooks/domjudge-backup.yml` to an encrypted staff machine, keep a private copy
  of the running image references, and actually restore a copy in isolation before changing the DB.
  Time a restart, a VM reboot and a clean restore separately. Verify contest, submissions, judgements,
  standings, credentials, worker registration and a new submission.
- [x] Preserve the demo data. The sole existing contest was the expired demo with 309 submissions.
  Ansible now reconciles the deployed compile bundles with the pinned DOMserver image.
  A future reset requires separate approval and an independent restore check.
- [ ] Preview the SSH migration one host at a time with the console available. Replace the old
  controller key, prove a fresh login, then revoke the old key. Verify the SSH drop-in, effective
  socket ports and rollback timer. Preserve trusted host keys.
- [ ] Stage the ACPC images by digest before the interruption. Use the portal on at most two VMs
  at once and log them out immediately. Follow [Full VM reapply](domjudge.md#full-vm-reapply).
  Drain the queue and stop old workers before changing the HTTP endpoint. Schedule downtime.
- [ ] Reapply `playbooks/site.yml` and separately `playbooks/monitoring.yml`. Reboot the three
  judgehosts serially for CPU isolation. Verify HTTPS from each client, reject wrong CA/name,
  check no peer can reach the backend, and check PHP cURL in the running judgehost trusts the CA.
  Confirm all nine distinct workers are enabled, polling and doing real runs. Verify CPUs 1–3 are
  isolated, CPU 0 remains available, time is synchronized and the 10-second refresh works.
- [ ] Check the actual configuration against inventory, including parallel judging, login and
  printing. Verify active compile script hashes, Kotlin main detection, PyPy, actual PCH hits
  with GCC 14 and all judgehost CPU flags. Run `playbooks/domjudge-smoke.yml` on a fresh demo
  and review every warning in Jury → Config checker. Run the operator checklist in
  CEIT-SSC/acm-knowledge-sharing, `domjudge/domjudge_checklist.md`.
- [ ] Check Grafana, Prometheus targets, every alert and current backup timestamps. Verify a stale
  poll triggers and clears, a missing backup is detected and a staff member receives the alert.
  Assign a dashboard watcher with a second machine checking both the judge and the control VM.
  Decide on a local alert channel that survives loss of internet. Check PHP-FPM saturation under load.

- [x] Apply the fixes of December 23 to acm5: `playbooks/control.yml` (backup, api) and `playbooks/monitoring.yml`.
  Deployed December 23, 2026. They keep one damaged file or team filesystem from stopping every report or every
  backup, and add the alert for a stopped backup server.

## This week · end-to-end and load rehearsals

Use disposable data. Keep credentials, sources and database dumps outside Git.

- [ ] Exercise the [roster workflow](control.md#a-contest-day-playbookscontest-dayyml) with missing,
  malformed, stale, locked, identical and new bundles. Force the second import to fail and check
  that backups and the published list are unchanged. Test a retry, an offline PC catching up,
  SSH push, forced logout and the signed version seen on every heartbeat.
- [ ] Run the image repository's hardware checklist and rehearse a full team journey, including
  both clients, every language, AC/WA/CE/TLE/RE, manual printing, quota and reprint, clarifications,
  login isolation, freeze/unfreeze, balloons, announcements and standings.
- [ ] Use **70 distinct visible teams** with representative submissions and problem sizes.
  Include cold and warmed workers, retries, scoreboards, team pages, real backup timers and printing.
  Rehearse a shuffled opening with A easiest, overlapping easy problems, all A submissions at once,
  rejudging a popular problem, historical openings and finishes, and the 2025 G/H timeout window.
  Run the same schedules sequentially as a comparison and restore parallel judging afterward.
- [ ] Repeat with one judgehost VM down (six workers). Separately interrupt a worker mid-run.
  For the [silent-worker incident](acm4-incident.md), test a bounded fetch deadline and
  reconciliation after a response is lost **after** assignment, in isolation. Keep manual
  serial recovery until this works. Check assignments before restarting any stale process.
- [ ] Power off a contestant PC, move to a spare PC and exercise offline login, local saves, full
  filesystems, lost connectivity and later reconciliation. Stop acm5 during a trial and check
  judging continues, staff can detect the outage, and pending copies resume. Test a print backlog.
  Run a five-hour soak with the intended number of PCs. Record disk growth with all backups.
- [ ] Record actual submission IDs, client times, server times, results, errors and per-worker
  timings. Verify the queue drains and there are no missing, duplicate or wrong verdicts,
  internal errors or HTTP 5xx. Keep sanitized results and compare per trial with
  [the agreed targets](capacity.md#slis-and-targets). During opening, queue p95/max ≤ 30/60 s,
  verdict p95/max ≤ 60/120 s, visible verdict p95 ≤ 75 s, pages and submissions p95 ≤ 2 s,
  submission p99 ≤ 3 s. Check steady state and the closing rush separately.

## Recovery during five hours

Run one authoritative DOMserver and database on acm1. A local 15-minute dump protects against
a bad import or accidental deletion only while an intact copy survives. Eight copies cover roughly
two hours. A reboot normally keeps the volumes. A full disk, failed upgrade, boot or filesystem
failure, lost virtual disk or accidental volume removal can require repair or restore.
A second front end cannot recover a missing database. Both VMs also share the storage cluster.

1. Record outage time, pause contest operations with the jury, inform teams and preserve logs.
   Identify network, VM, database or application failure at the console. Inspect disk space,
   service status and the latest successful dump. Restart only the affected component first.
   After any restart of the DOMserver or its TLS proxy, ask teams to reload the DOMjudge page. A
   page whose refresh met the outage stops updating by itself, and verdicts look stuck.
2. Keep the existing volumes if usable. Escalate a failed boot or storage issue to IT. If recovery
   requires another VM, prevent writes to the original before bringing up any restored system.
   Use [the restore procedure](domjudge.md#backups) and the matching images. Verify the address,
   certificate, PC firewall and worker connections before reopening. Never run two writable judges.
3. Reconcile submissions since the last good copy with the jury before resuming. Local team files
   do not reconstruct original submission timestamps. A workstation copy only protects data through
   the time it was fetched. Refresh it at agreed checkpoints and after major imports. If the jury
   cannot accept that loss window, require a tested shorter interval or replicated database logs.

## Contest preparation

- [ ] Confirm VM placement, CPU comparability and network capacity with IT. No resize is assumed.
  Time jury solutions on all nine workers under contention. Investigate deviations over 5%.
  Target ≤ 30 seconds for a worst accepted judging. Use at least 256 MiB unless every language
  has been checked at another limit. Prewarm all problems on every worker and verify coverage.
- [ ] Import teams (affiliations only after the last roster import, which clears them), room/seat assignments, problems, validators, schedule, scoring,
  time and memory limits. Validate all statements and samples. Disable demo and stale accounts,
  remove test data from public views and verify credentials for jury, print and balloon staff.
- [ ] Confirm final signed day list, image versions and desk map. Check spare media and machines.
  Set `deployment_stage: contest` and update its note after the final import. Apply
  `playbooks/site.yml --tags maintenance` to stop package updates on the five VMs. Reapply
  [the roster lock settings](control.md#a-contest-day-playbookscontest-dayyml). Verify both locks,
  the read-only status command and the continued availability of backups.
  Assign owners for recovery, printing, network, jury announcements and closing checks.
- [ ] Later on campus, separate Grafana and the print page from the contestant API behind a staff
  VPN compatible with Xray clients. Confirm the printer PC's OS and client support first. Test
  staff access, revocation and isolation. Until then, restrict access and trust the CA on staff PCs.

## To fix (December 23 static audit)

- [ ] **`acpc-backup-admin` busy unmount (`roles/backup_server/files/acpc-backup-admin`):** `umount_one` ignores
  unmount failures before unlinking the backing XFS image and `mount_one` accepts an existing mount at that path, so
  a busy unmount during a roster change can leave backups writing to an unlinked image. Fail loudly if unmount fails.
- [ ] **Single-host alerting on acm5 (`docs/monitoring.md`):** Prometheus and Grafana run on acm5 alongside backups
  and printing, so an acm5 outage takes down alerting too; maintain an independent staff-network watcher/check.
- [ ] **Silent PCs age out of dashboard counts (`roles/acpc_api/files/acpc-api`):** PC metrics are derived from ~1 h
  of idempotency records, so a dead PC drops out of the count while other PCs keep reporting (and never-seen PCs are
  absent).
- [ ] **Verify published signed roster after reload (`playbooks/contest-day.yml`):** confirm `GET /v1/teamlist`
  returns the exact published signed bundle (not only HTTP 200 on `/v1/health`) before pushing to PCs.
- [ ] **Persist print-done state before updating memory (`roles/acpc_api/files/acpc-api`,
  `roles/monitoring/files/rules.yml`):** write `PrintStore.done` to disk before mutating in-memory state so a write
  failure cannot hide a pending print job until restart, and alert on print persistence errors.
