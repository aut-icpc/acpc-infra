# Monitoring: Prometheus and Grafana for our own servers

Written and deployed 2026-12-10 (see the operations checklist). What it is for: seeing the contest's servers fail
before teams tell us, and knowing afterwards what failed (last year nobody could say). The SLOs it watches are
in [capacity.md](capacity.md). See the [operations checklist](readiness.md) for rollout status.

| What | Where | How |
| --- | --- | --- |
| CPU, memory, disks, network, clock, failed systemd units of **every VM** | vm.acm1-5 | Ubuntu's `prometheus-node-exporter` on `<vm>:9100` (role `node_exporter`) |
| **DOMjudge**: queued and judging submissions, teams logged in, submissions | vm.acm1 | DOMjudge's own `/api/v4/metrics/prometheus` over HTTPS, read-only API account `metrics` (role `domjudge` makes it) |
| **The contest PCs** (heard, silent, image and team-list versions, clocks) and **the print queue** | vm.acm5 | acpc-api's `/metrics` (answers only requests from vm.acm5 itself) |
| Each team's **backup filesystem** use, **certificate expiry** (judge, vm.acm5) | vm.acm5 | `acpc-monitor-textfile` every 5 minutes into node_exporter's textfile directory |
| Collection, 30 days of history, alert rules | vm.acm5 | Prometheus 3.16 in Docker, on `127.0.0.1:9090` only |
| Dashboard and the alerts' state | vm.acm5 | Grafana 13 in Docker, `https://<acm5>:3000` (vm.acm5's certificate), login `admin` |

Both images are pinned by digest and pulled through role `docker_compose`'s Docker Hub mirrors (about 250 MB
together; vm.acm5 needs AUT's portal for the pull and for Ubuntu's Docker packages). Grafana is told not to call
the internet (no update checks, news or plugin catalogue).

**Alert rules** (`roles/monitoring/files/rules.yml`): a target down; judging stalled (queued, nothing judging);
the judge queue long (> 12, warning) or breaching (> 30, critical: [capacity.md](capacity.md), the runbook R9);
a disk under 10% free; memory under 10%; a clock unsynchronised or off by > 0.5 s; a failed systemd unit;
rest-server, acpc-api or the backup mounts not running for a minute (critical; also when stopped or restarting,
which is not "failed"); a team's backup filesystem over 90%; contest PCs silent > 12 minutes or with unsynchronised clocks; a print job
waiting > 10 minutes; a certificate expiring within 30 days. They show in Grafana's dashboard ("Firing alerts")
and Prometheus's `/alerts`. **Where alerts are sent is not decided** (see the operations checklist): today someone has to look
at the dashboard (a screen in the staff room).

## Deploying

Use the existing `grafana-admin.vault` and `domjudge-metrics.vault` in the private
acpc-pki checkout. The full DOMserver role provisions the metrics account. Run monitoring
separately after the [coordinated rollout](domjudge.md#full-vm-reapply).
The server-only DOMjudge play can upgrade the server and change the worker endpoint.
It is unnecessary when merely updating dashboards.

```sh
ansible-playbook playbooks/monitoring.yml --ask-become-pass --vault-id acpc-pki@prompt --check --diff
ansible-playbook playbooks/monitoring.yml --ask-become-pass --vault-id acpc-pki@prompt
```

Grafana's admin password: `ansible-vault view --vault-id acpc-pki@prompt grafana-admin.vault` in acpc-pki. Who may
reach Grafana when UFW is active: `monitoring_grafana_allow_from` (staff's networks).

## Costs

- Docker on vm.acm5: one more daemon, one more thing to update.
- Prometheus and Grafana together use a few hundred MB of RAM and a few GB of disk for 30 days.
- Every VM listens on port 9100 (only vm.acm5 is let in when UFW is active; node_exporter shows no secrets).
- DOMjudge gets one more account (`metrics`, read-only API).

## Not included, on purpose

- **No exporter on the contest PCs.** Existing five-minute heartbeats carry health fields without additional listeners.
- rest-server's own `--prometheus` endpoint: it would show team names and their byte counts to anyone on the
  contest network who reaches port 8443; the textfile metrics give the use that matters (per-team fullness).
- MariaDB's exporter, container metrics (cAdvisor), Alertmanager: add when needed.

## All-team judging metrics and missing judgehosts (deployed 2026-12-13)

DOMjudge's visible-team submission gauges excluded our hidden demo team's submissions. The
dashboard and queue alerts now use a read-only snapshot of the live DOMjudge 9 queue on acm1.
The collector runs every ten seconds via `acpc-judge-metrics.timer`. It reads `queuetask`, `judgehost`,
`judging` and `submission` using the existing application account inside the database container and publishes
counts, aggregate timings, expected worker names and timestamps through node_exporter. There is no new listener.
Ansible derives expected workers from the inventory. Rerun after changing worker counts.

- `acpc_judge_queued` counts waiting judgings and `acpc_judge_active` counts started ones still in
  the queue. The original `domjudge_queuetasks` includes both and remains a useful cross-check.
  Metrics come from separate samples, so brief differences are expected.
- `JudgehostSilent` fires per inventory worker with a poll older than 60 seconds for 30 seconds.
  Disabled and missing registrations count as silent. `JudgeMetricsMissing` detects a missing
  or stale sample (older than 45 seconds for 30 seconds). Allow for the 15-second scrape interval.
- The Grafana overview shows reporting and expected counts. Inspect
  `time() - acpc_judge_last_poll_seconds` by worker. For a stale collector check
  `systemctl status acpc-judge-metrics.timer` and `journalctl -u acpc-judge-metrics` on acm1.
  For a silent worker see [judgehost recovery](domjudge.md#recover-a-silent-judgehost).

After inventory matches the running fleet, an existing deployment can update only these
metrics, alerts and dashboard. Run from the repository root with your usual Vault options.

```sh
ansible-playbook playbooks/monitoring.yml --limit vm.acm1:vm.acm5 --tags judge_metrics --ask-become-pass --check --diff
ansible-playbook playbooks/monitoring.yml --limit vm.acm1:vm.acm5 --tags judge_metrics --ask-become-pass
```


## Workers, backups and PC health

Reapply this playbook after changing worker counts. Check all nine poll ages and test the alerts.
The server collector reports initial submissions only for oldest wait and verdict p95. The p95
uses completed valid judgings from the last five minutes and whole seconds. Rejudgings are excluded.
The demo replay backdates submissions, so use its client timestamps for that test. Backup age uses
the latest completed dump directory, not a proof of restore. Alert at 25 minutes plus two minutes
of persistence. Verify the newest controller copy separately.

PCs add available RAM, swap used, free data space, failed units and the backup state of the team at the PC, or,
with nobody logged in, of work that may still be only there ([control.md](control.md), "Backup states").
`sudo acpc-pcs --json` shows individual measurements. The dashboard aggregates failures,
unsent changes and low disk space. Check the affected desk in `sudo acpc-pcs`. A stale timer or
failed restore needs attention even if a repository has room. A quiet team with no edits does
not need a new snapshot. Never move a team with pending local changes without securing them.
An acm5 outage takes the dashboard down too. Keep an independent check on the staff network.
