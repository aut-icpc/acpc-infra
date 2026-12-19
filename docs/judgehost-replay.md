# DOMjudge load tests and sizing decision, December 13–14, 2026

**Historical study.** The [nine-worker plan](capacity.md) supersedes these sizing recommendations.

**December 15 update. Rehearse 12 active judgedaemons for the planned shuffle.**
A stays easiest and the second easiest problem can land anywhere else. In this study
“B” denotes that second easy workload. The shuffled scenario spreads its first attempts
over minutes 6–12. The overlapping scenario models an easy B in minutes 5–8 alongside A
in minutes 4–6. **18 prewarmed workers** is the candidate for that overlap. Keep acm1 at
4 vCPU and 8 GB. Six workers were live on December 13. Losing one of three equal judgehost
VMs from an 18-worker layout leaves 12, which can miss the overlapping burst limits.
The earlier conclusion that 12 were sufficient for overlap relied on FIFO and pooled
percentiles. If the system must handle 70 teams submitting in the same second,
also rehearse 21 prewarmed workers. That
layout needs a contention check with just one housekeeping CPU per VM.

The December 13 measurements used a single hidden demo team, 253 accepted submissions
and 1,810 test runs. The December 14 compiler tests and simulations ran offline.

## Campus follow-up, December 14

At 16:05–16:07 UTC, SSH inspection with strict host key checking confirmed four online
vCPUs and about 8 GB RAM on each of acm1–4. On acm2–4, CPUs 1 and 2 were isolated.
Use `nproc --all` and `/sys/devices/system/cpu/online` for VM size. Plain `nproc` on
these judgehosts reported only the two CPUs available to the login process.
Verified HTTPS showed DOMjudge 9.0.2 with only the expired demo and three problems.

From 16:06:21 through 16:07:21 UTC we read `date +%s` and
`/var/lib/prometheus/node-exporter/acpc-judge.prom` on acm1 every ten seconds.
All six worker poll timestamps advanced across seven samples. No poll was older than
eight seconds at read time. Waiting and active counts were zero throughout. This checks
idle polling only. The proposed six or seven isolated judging CPUs per VM require a resize.
No submissions, VM changes or restarts were part of this check.

### December 14 verification and replay

At 16:33 UTC MariaDB confirmed an empty queue, six fresh polls and
`enable_parallel_judging=0`. We previewed the PCH playbook then ran it on the three
judgehosts. All six GCC 13 / GNU C++20 probes reported `verified` with an actual
`-H` hit, zero changes. We repeated only the `--cpp-only` command below once, saving
[the raw measurements](../tools/capacity/domserver-pch-2026-12-14.jsonl).

| Six workers, 30 C++ submissions | Mean service | p95 send to start | p95 send to verdict |
|---|---:|---:|---:|
| Dec 13 before PCH | 9.99 s | 35.62 s | 45.95 s |
| Dec 13 with PCH | 7.91 s | 26.52 s | 34.85 s |
| Dec 14 with PCH | 7.65 s | 24.42 s | 32.24 s |

IDs 280–309 remain in the demo database. All 30 were accepted. The status playbook
counted 50 recent run tasks on each worker, up from zero, and zero active or waiting
judgings at 16:35:23 UTC. The 40.66 s batch averaged 0.96 vCPU on acm1. The first
and last sends were 8.33 s apart. The slower posting rate can reduce queueing, so
compare service times too. The two days total 283 accepted submissions and 2,110 tests.
The original offline model still uses December 13 inputs only.

## DOMserver

The judgehosts compile and run solutions. The DOMserver handles submissions, scheduling,
results, scoring and web/API traffic with MariaDB and TLS on acm1. In the [initial measurements](domserver-measurements.md)
50 small public GETs/s used 1.02 vCPU for the VM, with p95 round trips around 31 ms.
During a burst of 30 C submissions, 300 tests and 401 background reads, acm1
averaged 0.75 vCPU and had at least 6.22 GiB available. The busiest sample averaged
1.33 vCPU. POST p95 was 168 ms while send-to-verdict p95 was 50.12 s. Four workers
were judging at the time. Recheck authenticated traffic, scoreboard and DB writes with
the larger fleet before changing acm1 or weakening commit durability.

## Recovery and visibility

The [initial run](domserver-measurements.md) found two stale workers. Before recovery, both acm4
PHP processes were sleeping in poll with established HTTP sockets to the DOMserver. A fresh request
from each container to `api/v4/info` succeeded. The last server poll on both workers was December 6.
The [December 14 investigation](acm4-incident.md) found an unattended networkd restart
at the same second as the last polls and no overall client timeout.

We deployed [all-team monitoring](monitoring.md#all-team-judging-metrics-and-missing-judgehosts-deployed-2026-12-13)
first. Prometheus fired JudgehostSilent for both acm4 workers. After checking the queue was idle,
we ran [serial recovery](domjudge.md#recover-a-silent-judgehost) with `--limit vm.acm4`, in check mode
then apply. The workers registered fresh polls one at a time. Both alerts cleared. A repeat preview
selected no workers. The admin API and MariaDB confirmed all six workers. The new collector
observed up to 19 waiting and six active judgings despite the hidden team. These are sampled values.
The Grafana API confirmed the new queries. The queue and active counts returned to zero.

During the follow-up, all 156 submissions were accepted. In the 10-minute database snapshot
at 14:10:27 UTC the six workers accounted for 1,110 tests, split 184/184 (acm2), 185/185 (acm3)
and 186/186 (acm4). Each worker handled 50 more tests in the final batch than in the snapshot at
14:08:07. The demo retains IDs 124–279 from this follow-up and 27–123 from the initial run.

## Did the simulation agree?

We took each batch of 30 accepted ten-test `boolfind` submissions, replayed its actual client
send offsets through the original scheduling and service assumptions, and compared the p95
seconds from send to verdict. Each simulation used 150 runs, seed 1, the actual language,
warm workers, no retries and uniform 0–5 second idle polling. This isolates a single burst from
the larger two-problem contest model. Service time below is the mean from judge start to end.

| Workers and solution | Actual mean service | Actual p95 verdict | Typical model p95 | Pessimistic model p95 |
|---|---:|---:|---:|---:|
| 4, C | 6.63 | 49.68 | 39.87 | 69.63 |
| 6, C | 6.64 | 29.65 | 25.52 | 44.26 |
| 6, C++ before PCH | 9.99 | 45.95 | 45.23 | 66.78 |
| 6, C++ with PCH | 7.91 | 34.85 | 30.90 | 50.61 |

The typical model was optimistic in each case, especially for C. The C++ replay before PCH
was within a second of the typical verdict projection. With PCH, mean service fell by 21% and
p95 verdict time fell by 24%. These are whole judging and queue measurements. A single pair of
serial POST batches cannot isolate compile time. Their arrival patterns and cache states differ.
The installed compile script hash matched `9.0.2-acpc.2`, GCC 13 and GNU C++20. GCC's `-H` trace
confirmed a PCH hit in all six chroots, including on a second Ansible pass with zero changes.
No downloads or AUT portal logins were needed.

The typical model predicted a 2.70 s reduction in mean service (9.41 → 6.71 s).
We measured 2.08 s. The p95 from client send to judging start fell from 35.62 to 26.52 s.
First-to-last send spans were 6.35 and 7.33 s. Synthetic historical timestamps in the expired
demo make stored submission times unsuitable for this calculation. A p95 of 30 submissions
is the second-slowest result. Treat this as a small comparison, especially for the tail.

## Compiler checks

We ran each of 12 small programs with and without a precompiled header (PCH) on both local
Ubuntu compilers. All 24 pairs matched. Ten programs per compiler printed 20. The deliberately
invalid source and the specific `#pragma GCC target("popcnt")` example failed with and without
PCH. The latter reported a target option mismatch. These results cover the tested sources only.

GCC's `-H` trace showed a hit on an initial `bits/stdc++.h`, an unrelated macro before it,
PBDS after it, a subsequent `#define int long long`, and the deliberately invalid program.
A preceding alias, a preceding vector include, `_GLIBCXX_DEBUG`, `NDEBUG` and the tested
optimize and target pragmas all prevented a hit. The example using individual headers had
no hit. This selection deliberately tests edge cases. Its hit fraction says nothing about
the fraction of teams that will benefit.

| Local compiler | Median plain build | Median PCH build | Reduction |
|---|---:|---:|---:|
| GCC 13.3.0, GNU C++20 | 2.60 s | 0.82 s | 68% |
| GCC 14.2.0, GNU C++23 | 3.44 s | 1.02 s | 70% |

These are separate local timings of the exact modified `boolfind` source submitted in the demo.
On the i5-7360U controller we used the contestant image as a sysroot, the compiler from the
image, host build tools and scratch `-isystem` directories with identical header copies.
Both sides used `-g -O2 -static` and the indicated standard. After a warm-up pair verified
by `-H`, we timed six pairs per compiler with alternating order using a monotonic clock.
Timing covered compiler invocation through static linking, excluding PCH creation, tracing
and execution. Each binary had to produce the same interactive transcript. The GCC 14 checks
do not validate a deployed acpc.3 image. See [installation and recovery](domjudge.md#precompiled-c-header).

## Projecting to 70 teams

Each row below represents 500 simulated openings per column. A **miss** means a contest
exceeded at least one [target](capacity.md#slis-and-targets). Queue wait must stay within
30 s at p95 and 60 s for every submission. Verdict latency must stay within 60 s at p95
and 120 s for every submission. We compute nearest-rank percentiles inside each contest.
The table counts contests with misses, even if only one submission exceeded a maximum.
These counts compare assumptions. They are not measured probabilities for contest day.

**A and B overlap, cold workers.** The first two columns use a fit to measured demo service
times with added solution runtime. The last two use the original pessimistic service profile.
Hit percentages are assumptions about C++ submissions only.

| Active workers | Fitted, all hits | Fitted, 50% hits | Pessimistic, all hits | Pessimistic, 50% hits |
|---:|---:|---:|---:|---:|
| 6 | 500 | 500 | 500 | 500 |
| 12 | 170 | 319 | 427 | 496 |
| 14 | 9 | 33 | 121 | 272 |
| 15 | 1 | 7 | 39 | 133 |
| 16 | 0 | 0 | 10 | 50 |
| 18 | 0 | 0 | 1 | 5 |
| 21 | 0 | 0 | 0 | 0 |

- **Why the earlier estimate changed.** At 12 workers with all hits and fitted costs, the
  median contest's p95 wait and verdict were only 11.70 and 34.69 s. Yet 166 contests
  had a wait over 60 s and 61 missed a p95 threshold, with overlap. Changing only dispatch
  to FIFO gave zero misses. The original model also pooled all submissions and used a
  percentile of maxima, obscuring individual bad openings.
- **Prewarming helps.** With 50% hits and warm workers, 12 missed in 223 fitted and 449
  pessimistic trials. Fourteen missed in 11 and 97. Eighteen missed in zero for both.
  Without any PCH hits, cold 18 missed in zero fitted and 14 pessimistic trials.
- **Timing matters.** Delaying the second easy problem to minutes 6–12 gave zero misses
  in 500 trials per profile at 12 cold workers with 50% hits. The median contest's p95
  wait and verdict were 1.96 and 29.41 s fitted, 2.82 and 33.61 s pessimistic.
  The December 10 model also listed 12 without PCH for the shuffled case, including two
  spare workers. The revised trials tested 12 active workers. If A and B overlap, even
  the tiny-program profile with all hits missed in 8 of 500 at 12. A late B cannot be assumed.
- **Hardware choice.** Three 8-vCPU VMs with six isolated judging CPUs and two for the OS,
  containers and other work give 18. Seven plus one gives 21, leaving 14 after losing a VM.
  That leaves less CPU for housekeeping. The model assumes identical per-worker throughput
  at either density. Prior probes found shared-cache effects, so benchmark both layouts
  before trading a housekeeping CPU for a worker. Neither proposed layout establishes that
  the targets hold after host loss. These are counts available from the outset, excluding
  in-flight losses and recovery time.

### All 70 teams submit A at the same instant

This stress case puts all first A submissions at minute 4 and keeps the burst schedule for
B and the same retry rules. At a 50% C++ hit rate, prewarming makes a large difference.
The wait column is the median across 500 contests of each contest’s p95 queue wait.

| Workers | Prewarmed | Fitted wait | Fitted misses | Pessimistic wait | Pessimistic misses |
|---:|:---:|---:|---:|---:|---:|
| 18 | No | 31.51 s | 437 | 40.48 s | 500 |
| 18 | Yes | 26.51 s | 7 | 30.46 s | 304 |
| 21 | No | 27.81 s | 5 | 36.01 s | 500 |
| 21 | Yes | 22.83 s | 0 | 26.00 s | 0 |

All 70 jobs enter the model together. Real POSTs may spread out, and acm1 must actually
accept and persist them. At 18 warm workers even the slower case had no queue wait over
60 s. Check the 30 s p95 threshold separately from the absolute maximum.

## Model details

[The offline study](../tools/capacity/rush_audit.py) uses the [original inputs](capacity.md#2-the-load-real-contest-data-and-our-scenarios)
and pairs the same seeds 1–500 across configurations. Each team first submits A (10 tests)
at a uniform time in minutes 4–6 and B (30 tests) in minutes 5–8. The shuffled case spreads
B over minutes 6–12. The simultaneous case moves all first attempts at A to minute 4.
Each team/problem keeps its language and PCH draw through retries. C++ is 85% of first
attempts. First attempts succeed with probability 0.52 and retries with 0.60, with at most
four attempts per team/problem and a 30–180 s delay after the actual verdict. The mean is
243.79 submissions including retries. The screen metric independently adds 0–30 s and
checks a 75 s p95. Web request latency, throughput and errors require a live test.

The local fork's `9.0.2-acpc.2` and `.3` share the relevant code. See
`webapp/src/Service/DOMJudgeService.php` (`maybeCreateJudgeTasks`),
`webapp/src/Controller/API/JudgehostController.php` and `judge/judgedaemon.main.php`.
With equal job priority, a team's recent outstanding queue entries move a new submission
back 60 virtual seconds per entry, at least one second beyond the largest recent rank.
This affects ordering only. We keep entries through completion, break ties by arrival and
simulate staggered idle polling with backoff from 0.1 to 5 s after work. We assign a whole
judging to one worker. DOMjudge can split test batches when workers are idle and can drop
queue entries before the final test finishes. The December 14 check confirmed parallel judging was disabled on the demo. The simulation cannot exactly reproduce those effects, busy-server slowdown,
worker contention or variations in real problem data.

Mean C service was 2.041 s for one test, 3.553 for four and 6.640 for ten. Fitting the
endpoints gives 0.511 s per test and predicts the four-test result within 0.021 s.
The problems use different checkers. This slope includes tiny program execution and
checking. C++ intercepts reproduce the observed ten-test means. The `tiny` profile
adds no further C/C++ runtime except timeouts. The `added` profile adds 1.10 times
the original solution runtime distribution as a sensitivity test. Both assume five
seconds for the first job per problem per worker unless prewarmed. The `pessimistic`
profile retains the original slower compile/run costs and ten seconds cold. Other languages
and the 30-test extrapolation have no corresponding live calibration.

## Reproduction

Follow the [original prerequisites and sampling method](domserver-measurements.md). Use a disposable
expired demo, six fresh workers and an authorized Vault file. The two replay commands add 156
submissions. The before run needs a baseline without PCH. Reuse the saved data for that baseline
on a system that already has PCH. No contest clock changes are needed.

```sh
/usr/bin/python tools/capacity/domserver_replay.py --submit-demo --compare \
  --vault-file /tmp/acpc-pki-pass > /tmp/six.jsonl
ansible-playbook playbooks/domjudge-pch.yml --limit domjudge_judgehosts --ask-become-pass --check --diff
ansible-playbook playbooks/domjudge-pch.yml --limit domjudge_judgehosts --ask-become-pass
/usr/bin/python tools/capacity/domserver_replay.py --submit-demo --cpp-only \
  --vault-file /tmp/acpc-pki-pass > /tmp/pch.jsonl
```

The comparison starts with six C warmups on boolfind, then 30 each of hello, fltcmp, boolfind in C,
and boolfind in C++ with `#include <bits/stdc++.h>` prepended to the fork's accepted solution.
The last batch is repeated after building the header. Each batch starts after the previous results
are verified. There is no additional read generator. The scripts use the historical replay offset
45 minutes plus 120–275 seconds, so calculate latencies from recorded client times.

## Offline reproduction

From the repository root, the Python analysis uses only the standard library and the
saved JSONL measurements. The first command summarizes the four live files. The
second reproduces the original comparison and historical FIFO grid. Use the third for
the current study. The final two commands need the local WF 2026 contestant image at
`../icpc-image/base/wf2026/root` (or use `--root`). The timing command also needs
`../domjudge-2026` with tag `9.0.2-acpc.2`. None of these commands contact the VMs.

```sh
/usr/bin/python tools/capacity/domserver_report.py tools/capacity/domserver-{reads,replay,six,pch}-2026-12-13.jsonl
/usr/bin/python tools/capacity/check_sizing.py
/usr/bin/python tools/capacity/rush_audit.py --trials 500 > /tmp/rush.jsonl
/usr/bin/python tools/capacity/check_pch.py > /tmp/compatibility.jsonl
/usr/bin/python tools/capacity/check_pch.py --benchmark > /tmp/pairs.jsonl
```

Compare against the [165 configurations](../tools/capacity/rush-audit-2026-12-14.jsonl),
[compiler outcomes](../tools/capacity/pch-check-2026-12-14.jsonl) and
[local build timings](../tools/capacity/pch-pairs-2026-12-14.jsonl). Build times vary by
machine and load. Run `/usr/bin/python -m unittest discover -s tests -p test_capacity.py`
for the offline regression checks.

## Campus rehearsal

This remains outstanding. The offline generator emits 140 team/problem records with first
attempt times in contest seconds, target verdicts, tests and retry delays. It sends nothing.

```sh
/usr/bin/python tools/capacity/rush_audit.py --scenario burst --trace-seed 1 > /tmp/burst.jsonl
/usr/bin/python tools/capacity/rush_audit.py --scenario simultaneous --trace-seed 1 > /tmp/same-time.jsonl
```

1. Use a disposable running contest and 70 distinct visible test accounts on the target image.
   Map attempts to checked sample solutions for real A and B in all five languages. For a
   50% hit scenario, use a compatible header-first source when `cpp_draw < 0.5` and an
   ordinary non-PCH variant otherwise. Verify known verdicts, the parallel judging setting,
   NTP, worker polls, CPU isolation and actual assigned runs. Keep team credentials out of logs.
2. Run the same schedules under normal scoreboard, team page and backup traffic. Time retries
   from the previous observed verdict for that problem. Use actual submission times, never the
   expired-demo replay offset. Record client POST and page times separately from server queue
   and verdict times. Check every submission ID, expected verdict and test count.
3. Compare cold and prewarmed openings. Verify each worker has run each problem before a warm
   trial. Run the shuffled, overlapping and simultaneous workloads on nine, then six workers.
   Replay opening, peak, closing and rejudging workloads. Measure CPU contention, timings and
   the effect of parallel judging. A mid-run outage needs a separate drill.

4. Evaluate the four queue and verdict limits per trial, plus page and submission p95 ≤ 2 s,
   submission p99 ≤ 3 s, visible verdict p95 ≤ 75 s, zero 5xx, lost submissions, internal
   errors or incorrect verdicts. Check the queue drains and all workers still poll. Preserve
   sanitized raw observations and repeat for several seeds before committing to a layout.


## Running the 70-team campus rehearsal

`tools/capacity/live_rehearsal.py` requires the campus judge in test stage, a private disposable
roster and the ACPC PKI vault. It uses 70 real team accounts, checks for their visibility and refuses
to measure a contest with existing submissions. The generated inputs and sources are synthetic.
The historical closing and G/H profiles use only arrival offsets, language, verdict and run counts
from the private 2025 archive. They keep the same team grouping and use synthetic problem data.

Create a new uniquely named rehearsal contest for each trial, then run it with the requested
parallel setting. Use the same seed, profile and scale for a matched pair. For example, from the
infrastructure checkout:

```sh
python3 tools/capacity/live_rehearsal.py create acpc-rehearsal-sample --roster "$roster" --vault-file "$pki_vault_file"
python3 tools/capacity/live_rehearsal.py run acpc-rehearsal-sample --roster "$roster" --vault-file "$pki_vault_file" --profile shuffled --mode parallel
```

The runner records submission IDs, client POST times, terminal verdicts, queue and verdict latency,
team and scoreboard request times, and the first display of each verdict on the authenticated team page. It checks every expected verdict. The simultaneous profile
offers the first A submissions together. A scale below one speeds up subsequent arrivals and retries.
Record the scale with the results because an accelerated run applies more pressure than the same
trace at normal speed. Use the [parallel settings play](domjudge.md#parallel-judging) to switch modes
and restore parallel after measuring. Publishing the same roster to the backup control service is a
separate operation requiring confirmation when replacing a different live version.
