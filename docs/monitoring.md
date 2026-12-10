# Monitoring: Prometheus and Grafana for our own servers

Written 2026-12-10 (README item 15), **not deployed yet**. What it is for: seeing the contest's servers fail
before teams tell us, and knowing afterwards what failed (last year nobody could say). The SLOs it watches are
in [capacity.md](capacity.md).

| What | Where | How |
| --- | --- | --- |
| CPU, memory, disks, network, clock, failed systemd units of **every VM** | vm.acm1-5 | Ubuntu's `prometheus-node-exporter` on `<vm>:9100` (role `node_exporter`) |
| **DOMjudge**: queued and judging submissions, teams logged in, submissions | vm.acm1 | DOMjudge's own `/prometheus/metrics` over HTTPS, read-only API account `metrics` (role `domjudge` makes it) |
| **The contest PCs** (heard, silent, image and team-list versions, clocks) and **the print queue** | vm.acm5 | acpc-api's `/metrics` (answers only requests from vm.acm5 itself) |
| Each team's **backup filesystem** use, **certificate expiry** (judge, vm.acm5) | vm.acm5 | `acpc-monitor-textfile` every 5 minutes into node_exporter's textfile directory |
| Collection, 30 days of history, alert rules | vm.acm5 | Prometheus 3.16 in Docker, on `127.0.0.1:9090` only |
| Dashboard and the alerts' state | vm.acm5 | Grafana 13 in Docker, `https://<acm5>:3000` (vm.acm5's certificate), login `admin` |

Both images are pinned by digest and pulled through role `docker_compose`'s Docker Hub mirrors (about 250 MB
together; vm.acm5 needs AUT's portal for the pull and for Ubuntu's Docker packages). Grafana is told not to call
the internet (no update checks, news or plugin catalogue).

**Alert rules** (`roles/monitoring/files/rules.yml`): a target down; judging stalled (queued, nothing judging);
the judge queue long (> 12, warning) or breaching (> 30, critical: [capacity.md](capacity.md), the runbook R9);
a disk under 10% free; memory under 10%; a clock unsynchronised or off by > 0.5 s; a failed systemd unit; a
team's backup filesystem over 90%; contest PCs silent > 12 minutes or with unsynchronised clocks; a print job
waiting > 10 minutes; a certificate expiring within 30 days. They show in Grafana's dashboard ("Firing alerts")
and Prometheus's `/alerts`. **Where alerts are sent is not decided** (README item 15): today someone has to look
at the dashboard (a screen in the staff room).

## Deploying

Two secrets in aut-icpc/acpc-pki first (vault ID `acpc-pki`, like `domjudge-admin.vault`):

```sh
cd ../acpc-pki
for f in grafana-admin domjudge-metrics; do
  head -c 24 /dev/urandom | base64 | tr -d '\n/+=' > /tmp/s && \
  ansible-vault encrypt --vault-id acpc-pki@/tmp/acpc-pki-pass --output $f.vault /tmp/s && rm /tmp/s
done
git add grafana-admin.vault domjudge-metrics.vault && git commit -m "Monitoring secrets" && git push
```

Then, from this repository (DOMjudge's part makes the `metrics` account; it needs DOMjudge's admin password):

```sh
.venv/bin/ansible-playbook playbooks/domjudge.yml --limit domjudge_servers --ask-become-pass --vault-id acpc-pki@prompt
.venv/bin/ansible-playbook playbooks/monitoring.yml --ask-become-pass --vault-id acpc-pki@prompt
```

Grafana's admin password: `ansible-vault view --vault-id acpc-pki@prompt grafana-admin.vault` in acpc-pki. Who may
reach Grafana when UFW is active: `monitoring_grafana_allow_from` (staff's networks).

## Costs

- Docker on vm.acm5 (until now only systemd services there): one more daemon, one more thing to update.
- Prometheus and Grafana together use a few hundred MB of RAM and a few GB of disk for 30 days.
- Every VM listens on port 9100 (only vm.acm5 is let in when UFW is active; node_exporter shows no secrets).
- DOMjudge gets one more account (`metrics`, read-only API).

## Not included, on purpose

- **No exporter on the contest PCs.** Whether we need metrics from every PC is undecided (README item 15b); the
  PCs already send a heartbeat every 5 minutes, which acpc-api turns into the "PCs" metrics above.
- rest-server's own `--prometheus` endpoint: it would show team names and their byte counts to anyone on the
  contest network who reaches port 8443; the textfile metrics give the use that matters (per-team fullness).
- MariaDB's exporter, container metrics (cAdvisor), Alertmanager: add when needed.
