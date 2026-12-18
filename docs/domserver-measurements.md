# Measuring the DOMserver on vm.acm1, 2026-12-13

**Follow-up.** The [six-worker replay](judgehost-replay.md) verified acm4 recovery, new
monitoring for hidden submissions and the deployed C++ precompiled header after this first run.

**Keep acm1 at 4 vCPU and 8 GB for the next rehearsal.** The current measurements give no reason
to double either resource. They also leave open how acm1 performs with 18–21 active workers, real
contest data and 70 simultaneous teams. The earlier 30–100 ms PHP assumption in
[capacity.md](capacity.md) was never a measurement of CPU time.

## Results

13:47–13:55 UTC over university Wi-Fi. DOMjudge 9.0.2 in prod mode (test deployment, image ID
917766a632dd), MariaDB 10.11.19 with a 1 GiB buffer pool and flush at every commit. The controller
observed 4 vCPUs, 7,940 MiB RAM and 9.1 GiB free on the root filesystem. There were no VM,
service, isolation or database configuration changes.

| Public API target | Successful requests | Mean whole VM vCPUs | Mean app + DB + TLS vCPUs | Round p95 latency |
|---|---:|---:|---:|---:|
| Background, three rounds | 0 probe GETs | 0.102 | 0.073 | — |
| 10 GET/s, two rounds | 600 | 0.334 | 0.295 | 35.2 / 34.8 ms |
| 50 GET/s, two rounds | 3,000 | 1.017 | 0.925 | 30.8 / 30.3 ms |

No skipped slots or HTTP errors. At 50/s, incremental CPU across the three containers was
(0.925 − 0.073) / 50 = **17 ms per GET**. At 10/s it was 22 ms. Those figures apply to the
small public read mix only. The cost of the judgehost write endpoint cannot be inferred from them.

| Replay batch | Wall time | Mean VM vCPUs | Peak sampled vCPUs | POST p95 | Send to judging start p95 | Send to verdict p95 |
|---|---:|---:|---:|---:|---:|---:|
| 30 × hello, 30 tests | 17.15 s | 0.758 | 1.010 | 109 ms | 12.45 s | 14.50 s |
| 30 × boolfind, 300 tests | 53.28 s | 0.574 | 1.199 | 126 ms | 43.73 s | 49.68 s |
| Same plus 401 public reads | 54.50 s | 0.747 | 1.328 | 168 ms | 43.48 s | 50.12 s |

The mixed batch used 19% of the VM on average, with about 6.22 GiB available at the lowest sample.
Of the 0.747 vCPU, the app used 0.566, MariaDB 0.126 and TLS 0.005. Judging itself averaged
6.64 s per submission, so most of the long wait came before judging began. Mean guest write time
was 1.11 ms and VM I/O wait averaged 0.061 of a CPU. Neither CPU saturation nor sustained disk
pressure was evident at this load. There is no basis here to weaken commit durability.
The controller clock trailed the server by roughly 55 ms at batch start. Treat cross-machine
timings as approximate, including network transit. This is a burst from one team, and the send
time differs from the stored submission time used in the contest SLO.

### Cross-checks and limitations

- 97/97 AC including seven initial submissions, IDs 27–123, 700 completed tests. These records
  remain in the test database. Admin API checks found no pending judgements after the replay.
- **Only four workers participated.** The final database query counted 198 and 188 run tasks
  on acm2, 157 each on acm3, zero on acm4 in the preceding ten minutes. Both acm4 workers
  were enabled but last polled 2026-12-06 03:13:14 UTC. SSH, node_exporter and the two Compose
  containers were up. The cause was not established. Verify fresh poll times and actual task
  assignments after recovery. No workers were restarted.
- The first team returned by the admin API was hidden. DOMjudge's MetricsController filters for
  visible submissions. Prometheus showed `domjudge_submissions_total` stuck at 21 and zero queued
  or judging submissions even during this replay. The global `domjudge_queuetasks` reached 30
  and returned to zero. The initial 72-hour check of visible submissions also showed zero changes.
  Use visible test teams for the next stress test and confirm alert coverage.
- MariaDB status at 13:51:02 and 13:54:31 UTC showed data fsyncs 470690 → 477985, log writes
  469312 → 476354, unchanged row lock time (4637 ms), zero log waits and zero slow queries.
  These server-wide counters include background traffic. Performance Schema was off.
  The per-worker task breakdown was added to the status query for the final snapshot.
- Repeat with actual team logins, the scoreboard, real problem sizes, the target worker count
  and simultaneous backups. A faster judge fleet will report more tests per second. These data
  do not establish maximum throughput, the vCPU minimum, or performance at the design point.


## How to reproduce

Use the repository root on the university network. The controller used /usr/bin/python 3.14.10,
requests 2.34.2, PyYAML, Git, OpenSSH and Ansible. The probes read the local inventory, verify
HTTPS using the ACPC CA and use strict SSH host key checking with the existing controller key.
They require the test deployment and an expired demo contest. No changes to VM sizing, application
configuration, contest schedule or database settings are needed.

Read test only, about 3½ minutes. Pick new output names to preserve the original measurements.

```sh
/usr/bin/python tools/capacity/domserver_probe.py --run > /tmp/reads.jsonl
```

The client made anonymous HTTPS GETs to `/api/v4/contests/demo/` in a repeating sequence of
`submissions`, `problems`, `state` and `clarifications`. The demo exposed 20 submissions, three problems
and no clarifications. The scoreboard required privileges. Each worker reused a requests session.
After initial discovery, seven 30-second phases targeted 0, 10, 50, 0, 50, 10 and 0 requests/s.
At most eight requests were in flight. Late slots were skipped. Latency uses the controller's
monotonic clock from just before GET through JSON decoding, including Wi-Fi, TLS and server time.
Percentiles use nearest rank. No API payloads or credentials are recorded.

## Counters

The SSH sampler runs as the normal login user on acm1. It identifies the three Docker cgroups
by process name. `app` includes PHP-FPM and the DOMserver's own nginx, `db` is MariaDB and
`tls` is the front nginx. Each value is the difference of cgroup v2 `cpu.stat` usage_usec divided
by 1,000,000 and by elapsed server monotonic seconds. One unit means one fully occupied vCPU.
The independent VM total uses /proc/stat user + nice + system + irq + softirq, divided by
CLK_TCK and time. It includes other processes. I/O wait is separate. Available memory comes from
/proc/meminfo. Average guest write time is the change in /sys/block/sda/stat field 8 divided
by the change in field 5. This covers the whole virtual disk and cannot isolate database fsyncs
or measure the underlying vSAN drives. Samples are five seconds apart for reads.

## Replay procedure

**This adds 97 permanent test submissions and updates the demo scoreboard.** Use only on disposable
demo data with authorization. A retry creates more records. Use the existing PKI checkout
(`../acpc-pki` or `ACPC_PKI_DIR`) and `../domjudge-2026` with the acpc.2 tag. The local Vault password
files must be private. The status playbook requires the controller's sudo Vault. The replay only
needs the PKI Vault, which ansible-vault uses to decrypt the demo admin password in memory.

```sh
ansible-playbook tools/capacity/domserver_status.yml --syntax-check --limit vm.acm1
ansible-playbook tools/capacity/domserver_status.yml --limit vm.acm1 --check --diff \
  -e "@$HOME/.config/acm/secrets.yml" --vault-id default@/tmp/infra-password
/usr/bin/python tools/capacity/domserver_replay.py --submit-demo \
  --vault-file /tmp/acpc-pki-pass > /tmp/replay.jsonl
ansible-playbook tools/capacity/domserver_status.yml --limit vm.acm1 --check --diff \
  -e "@$HOME/.config/acm/secrets.yml" --vault-id default@/tmp/infra-password
```

1. The admin API client used the first team returned by `GET /api/v4/contests/demo/teams` (three
   teams). Each multipart POST to `/api/v4/contests/demo/submissions` sent a C file and the API
   writer's replay time, beginning 45 minutes into the original demo on December 7 and incrementing
   by one synthetic second per submission. This lets the expired demo judge the solutions.
   **Never derive queue latency from these submissions' stored submission times.** The controller
   recorded actual UTC send times and used the API judgement end times for observed verdict latency.
   This assumes synchronized clocks. POST latency is measured locally using a monotonic clock.
2. First submit one and then six copies of the accepted C solution from the fork's
   `example_problems/boolfind/submissions/accepted/boolfind-test-correct.c` (tag `9.0.2-acpc.2`,
   checked by SHA-256). This interactive problem has ten tests. These initial batches exercise the
   cold path, without guaranteeing that every worker is warm.
3. After a 15-second idle sample before each batch, submit 30 copies serially as fast as the
   HTTPS responses allow. The first batch uses the one-test `hello` program included in the script,
   the second uses `boolfind`, the third repeats `boolfind` with about eight anonymous GETs/s
   from the same mix as the read test during the wait for verdicts. There is one submitting
   client, no simultaneous team logins and no browser automation.
4. Sample just before posting and after each judgement poll (roughly once per second after all
   POSTs). End at the first poll that sees all verdicts, including up to one poll interval of idle
   time. Verify every verdict is AC and count the individual test runs with the runs API.
   Batch CPU includes posting, all judging traffic, polling and background tasks. The first sample
   interval covers the entire POST burst. Reported peaks are interval averages.

Offline analysis of this run from the project root (no credentials or network needed):

```sh
/usr/bin/python tools/capacity/domserver_report.py \
  tools/capacity/domserver-{reads,replay}-2026-12-13.jsonl
```
