# Judging capacity: the opening rush (SLOs and sizing)

**December 18 decision.** Use nine active workers on the three existing four-vCPU guests,
three isolated cores and one housekeeping CPU per guest, with parallel judging on. Keep acm1
at four vCPUs and 8 GB. The 12/18/21 layouts in the earlier study are sensitivity cases.
Rehearse the [current plan](readiness.md) with nine and with six after losing one VM.

Run `python3 tools/capacity/rush_audit.py --contest --trials 500` for the
[offline projection](../tools/capacity/nine-2026-12-18.jsonl), 50% C++ header hits,
ten-second refresh. Warm workers, median per-contest p95 in seconds and trials exceeding any
queue or verdict target:

| Scenario | Fitted wait / verdict | Fitted misses | Pessimistic wait / verdict | Pessimistic misses |
|---|---|---|---|---|
| A first, second easy problem spread over minutes 6–12 | 4.67 / 29.80 | 9/500 | 7.16 / 33.29 | 40/500 |
| Easy problems overlap | 83.65 / 97.69 | 500/500 | 101.58 / 117.28 | 500/500 |
| Simultaneous A | 65.99 / 76.08 | 500/500 | 86.51 / 100.63 | 500/500 |

All shuffled misses above were individual waits over 60 seconds. With one VM lost the fitted
shuffled case missed in 483/500 trials. These are synthetic inputs calibrated on earlier demos.
The model serializes each submission, omits shared-core contention and cannot establish the effect
of parallel judging. Measure actual overhead, problem size and arrival timing on campus.

## December 19 campus measurements

All nine judgehosts ran the released images with the ACPC compiler settings. The matched
simultaneous trial used 70 visible teams, the same seeded arrivals and retry sequence, and
239 terminal verdicts in each mode. The first A submissions were offered together. Subsequent
arrivals and retries used one quarter of their normal spacing for this stress trial. Each run
also generated about 7,000 team, scoreboard and API reads.

| Trial | Verdicts | Queue p95 | Verdict p95 | POST p95 | Page and API GET p95 |
|---|---:|---:|---:|---:|---:|
| Shuffled opening at original pace | 239 | 9.18 s | 37.55 s | 120 ms | 95 ms |
| Easy problems overlap at original pace | 239 | 129.64 s | 147.60 s | 195 ms | 103 ms |
| Simultaneous stress, parallel | 239 | 352.81 s | 371.21 s | 797 ms | 99 ms |
| Simultaneous stress, sequential | 239 | 344.98 s | 359.12 s | 960 ms | 86 ms |
| 2025 final five minutes, with separate rejudging | 49 | 1.76 s | 23.23 s | 105 ms | 73 ms |
| Same closing arrivals at half spacing, six workers | 49 | 4.34 s | 22.42 s | 419 ms | 209 ms |
| 2025 G/H window, accelerated synthetic replay | 7 | 1.27 s | 13.15 s | 109 ms | 73 ms |

Every completed verdict matched the generated input. The original-pace shuffled opening passed
the queue, verdict and HTTP targets. Its longest queue wait was 33.20 seconds and its longest
verdict took 58.29 seconds. Database records confirm all nine workers processed test runs.
The closing run replayed 49 actual
arrival offsets and used synthetic solutions and tests. A scoped rejudging overlapped it and
finished 115 submissions with unchanged verdicts in 158 seconds. The G/H run used the
observed mix of timeouts and accepted solutions with synthetic five-second problems.
The separate six-worker trial stopped the three acm4 services. It reproduced all 49 closing
verdicts at half arrival spacing, with a team-visible verdict p95 of 28.38 seconds. Prometheus
fired for all three missing workers. The serial recovery play brought them back and the alerts
cleared.

The overlap and both simultaneous runs missed the judging targets while submissions and reads stayed
within their targets. The overlap verdict appeared on team pages at 149.92 seconds p95. The sampled acm1 window peaked at 1.35 busy CPU cores and had about
6 GiB of available RAM. The queue reached 145 waiting submissions during that window.
This points to the end-to-end judging path under pressure. Keep the agreed VM sizes and
parallel judging. Recheck against the actual problem packages and their slowest accepted solutions.

## Historical openings and finishes

The six main events below started on Fridays in Tehran. Selection used the contest name,
problem set, schedule and participation. Demos, familiarisation events and the separate
2019 second contest are excluded. The 2023 main event had 14 problems and ran from 09:10
to 14:10 on April 7. Its separate three-problem demo had three submissions on April 5–6.

Each stored submission ID counts once, including retries, errors and later invalidations.
Rejudgings add work separately. AC uses the final verdict. Teams means distinct team IDs
with submissions during the indicated interval. These counts measure arrivals. CPU cost
depends on the submitted programs and tests. The 122 arrivals in the 2023 opening had
85 accepted verdicts, 30 wrong answers, five compiler errors and two no-output verdicts.

| Friday | Five-hour submissions | Teams | AC | Other verdicts | Opening 30 min / teams | Closing 30 min / teams | Peak 5 min, opening / closing | Peak 1 min, opening / closing |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 2017-11-03 | 916 | 86 | 207 | 709 | 102 / 42 | 83 / 29 | 30 / 32 | 9 / 13 |
| 2019-11-08 | 627 | 55 | 139 | 488 | 136 / 38 | 71 / 25 | 38 / 22 | 14 / 7 |
| 2020-11-27 | 1,920 | 119 | 628 | 1,292 | 357 / 110 | 242 / 70 | 105 / 90 | 27 / 28 |
| 2023-04-07 | 729 | 55 | 233 | 496 | 122 / 49 | 111 / 40 | 32 / 42 | 10 / 11 |
| 2024-11-15 | 900 | 55 | 261 | 639 | 155 / 43 | 125 / 38 | 41 / 45 | 13 / 14 |
| 2025-11-07 | 625 | 53 | 238 | 387 | 69 / 39 | 103 / 37 | 18 / 49 | 6 / 17 |

The 2020 database end time is dated a year later. The table uses five hours from the
recorded start for comparability. Another 25 submissions arrived later that Friday.
The archived schedule retains all 1,945. Rows marked worker-only in the local archive
lack arrival timestamps and cannot support this comparison.

All six events had more submissions in the final five minutes than in the first five.
These fixed windows compare the same point in each contest, while the rolling peaks
above capture bursts anywhere in the opening and closing half-hours.

| Window | 2017 | 2019 | 2020 | 2023 | 2024 | 2025 |
|---|---:|---:|---:|---:|---:|---:|
| First five minutes | 0 | 15 | 74 | 7 | 19 | 6 |
| Last five minutes | 7 | 20 | 89 | 40 | 45 | 49 |

For reproduction use the private archive index under `backups/domjudge-history/`.
Divide `offset_ns` in each main event's `replay.jsonl` by 1,000,000,000 to get seconds.
Use [0, 1800) and [16200, 18000) for half-hours, [0, 300) and [17700, 18000) for five
minutes. For each peak count arrivals in a rolling 60 or 300 seconds within the respective
half-hour, including the left endpoint and excluding the right. Only 2025 had more arrivals
in the last half-hour than the first. Four of six had a higher closing five-minute peak.
Replay both windows. The closing rush can include rejudgings and faces tighter steady-state
latency targets. Keep the underlying records out of Git.

## December 10 model

**Historical study below.** The original targets and scenarios remain in use. The original
sizing and recommendations in sections 4–6 have been superseded. The December 10 model
pooled submissions, used FIFO and assumed a loss of only two workers in its sizing table.

Written 2026-12-10. The question: in the first minutes every team submits the two easy problems, and the
judge falls behind. What wait is acceptable, and what does it take to stay inside it, with margins and
worst cases? Inputs are measurements where we could make them, real contest data, and a queue model
(`tools/capacity/`); every unmeasured number is marked, with a range.

**Original estimate (December 10).** The judge is not "dying": it queues. With today's **6 judgedaemons** the modelled opening
rush gives a p95 time to verdict of **2-4 minutes** and a queue that takes 17-21 minutes to drain. To meet the
SLO below with one judgehost VM lost, we need **14 judgedaemons** (7 judgehost VMs of today's shape) **with a
precompiled `bits/stdc++.h`**, or **18** (9 VMs) without it, if A and B come at once (the design point);
**10 or 12** if the shuffled B is found a few minutes after A (the expected case, §2). Then prewarm every
daemon before the start, drop the team page's refresh from 30 s to 10 s, keep memory limits at 256 MB
(32 MB breaks Java, Kotlin and Python outright), and load-test before the contest to confirm the two numbers
we could not measure.

## 1. What "good" means: the SLOs

### Why the wait matters, beyond comfort

- **Penalty is counted at submission time**, not verdict time (ICPC scoring; DOMjudge the same), so a slow
  judge costs no penalty directly. But a **Wrong Answer that arrives late delays the fix**, and every minute
  until the accepted submission is a penalty minute. A team that waits 3 minutes for its WA pays ~3 penalty
  minutes more than a team judged at once.
- **Fairness matters.** Wait time depends on arrival order and a team’s pending submissions. Teams early in the burst get fast verdicts, teams in the middle wait minutes. Regional ranks
  are routinely separated by a few penalty minutes; a judge-induced difference of more than about one minute
  is a fairness problem.
- **Psychology.** Response-time research: ~1 s keeps flow, ~10 s is the limit of attention, beyond that people
  switch tasks ([Nielsen](https://www.nngroup.com/articles/response-times-3-important-limits/)); a judge
  cannot be under 10 s for problem B anyway (below), so teams will switch tasks, which is fine if the wait is
  *predictable*. Waits that are uncertain or unexplained feel longer and cause anxiety
  ([Maister, "The Psychology of Waiting Lines"](https://uen.pressbooks.pub/servicesmgt/chapter/chapter-12-the-psychology-of-waiting/));
  visible progress reduces it ([Myers, CHI '85](https://www.cs.cmu.edu/~bam/papers/percentdoneCHI85.pdf)).
  DOMjudge shows only "pending". In practice, past about two minutes of "pending" teams start sending
  clarification requests ("is the judge down?"), staff get pulled into answering them, and teams stop
  trusting the system, which costs them more than the minutes.

So: **one minute** as the p95 bound (≈ at most one penalty minute of distortion for most teams), **two
minutes** as the hard ceiling (beyond it, the clarification storm and loss of trust).

### SLIs and targets

Measured per submission, from the moment DOMjudge stores it.

| SLI | Opening rush (first 30 min) | Steady state |
|---|---|---|
| **Queue wait**: submitted → a judgedaemon starts it. | p95 ≤ 30 s, max ≤ 60 s | p95 ≤ 10 s |
| **Verdict latency**: submitted → verdict stored | p95 ≤ 60 s, max ≤ 120 s | p95 ≤ 30 s |
| **Verdict seen**: + the team page's refresh | p95 ≤ 75 s | p95 ≤ 40 s |
| Submissions lost, judging errors (`internal error`), verdicts wrong because of the infrastructure | **0** | 0 |
| Team pages and submit (DOMserver) | p95 ≤ 2 s, p99 submit ≤ 3 s, no 5xx | same |

Plus one **budget for the jury**, because no hardware can fix it: **a problem's worst accepted judging
(compile + every test near the time limit) should fit in 30 s** on the judge (§4, problem B breaks it).

Error budget for the rush: the targets may be missed in the *adversarial* case only (§3), never in the
design case.

## 2. The load: real contest data and our scenarios

**Real data** (`tools/capacity/scoreboard_rush.py` on the published scoreboards; each team's tries on a
problem are counted at its solve minute, which bunches them up: an upper bound on peaks):

| Contest | Teams | Easiest problem | Busiest 1 min | Busiest 5 min | Busiest 10 min |
|---|---|---|---|---|---|
| [ICPC East Division 2026](https://east.na.icpc.global/scoreboard/2026/eastdiv/index.html) | 258 | A: tried by 249, **1.90 submissions per team**, first solve min 13, median min 25 | 45 (0.17/team) | 159 (0.62/team) | 268 (1.04/team) |
| [ICPC Pacific Northwest 2026](https://pnw.na.icpc.global/scoreboard/2026/real/index.html) | 124 | tried by 74, 1.26 per team, first solve min 4 | 23 (0.19/team) | 48 (0.39/team) | 66 (0.53/team) |

Scaled to **70 teams**: about **12 submissions in the busiest minute, 43 in five, 73 in ten**.

**Our problems** (as given 2026-12-10): **A** 10 tests, **B** 30 tests, both 1 s and 256 MB, both easy.
**Language mix** (assumption, typical for regionals): C++ 85%, Python 8%, Java 5%, Kotlin 1%, C 1%.
**Verdicts** (East's easiest problem: 52% of submissions accepted): first try AC 52%, retry AC 60%;
the rest WA 58%, TLE 15%, RTE 12%, CE 15%; up to 4 tries; a team retries 30-180 s after its verdict, so a slow
judge also delays the retries (the model feeds that back).

| Scenario | First tries | Judgings in total | Compared to real data |
|---|---|---|---|
| **observed** | East's busiest 10 minutes, scaled | ~73 | as measured |
| **user** (as asked) | every team: A within minutes 0-10, B within 2-12 | ~245 | ~3x the busiest real 10 min |
| **burst** (design point) | A within the *same two minutes* (4-6), B within 5-8: trivial problems, everyone reads them at once | ~245, most within 4 min | the harshest plausible start |
| **shuffled** (expected) | A as in burst; B is shuffled into the set: first tries spread over minutes 6-12 | ~245, over ~8 min | likely, not guaranteed |

**Why the shuffled case is not the design point:** teams of three split the problem set between them, so an
easy problem is found within minutes wherever it is; and the first accepted B on the scoreboard sends every
team to B within minutes ("scoreboard following"), which bunches the arrivals up again. Shuffling spreads
the load out on average; it does not bound it.

Growth margin: each scenario also with **105 teams** (1.5x).

## 3. What one judging costs (measured)

Measured 2026-12-10 in the contestant image's build VM, which has the judge's exact toolchain (gcc-14 14.2.0,
OpenJDK 21.0.8, kotlinc 1.9.24, PyPy 7.3.18), with the judge's exact command lines
(`tools/capacity/run.sh`), then scaled to the judgehosts with one CPU probe run on both
(`tools/capacity/probe.py`, Ubuntu 24.04's python3.12 on both sides):

| | Build VM (i5-7360U) | acm2 / acm3 (E5-2687W v4) | acm4 (E5-2690 v4) | acm1 / acm5 (Gold 6148) |
|---|---|---|---|---|
| probe, s (lower is faster) | 0.157 | 0.169-0.172 | 0.166 | 0.155 |

So the judging CPUs are **~10% slower** than the measuring machine (factor 1.10; pessimistic 1.25). acm4 is
*not* slower per core than acm2/3 in this probe (`docs/domjudge.md` "Placement" assumed it is, from the
base clock): confirm with the jury's solutions timed on each judgehost before deciding to drop it.

**Compile** (warm caches; cold first compile +0.9 s), and **memory**:

| | Compile | Run, small / 200k-number input | Peak memory, small / big |
|---|---|---|---|
| **C++** (`bits/stdc++.h`) | **3.75 s** (cold 4.6) | 0.003 / 0.08 s | 2 / 16 MB |
| C++ with only the needed headers | 1.50 s | | |
| **C++ with a precompiled `bits/stdc++.h`** | **1.36 s** (same output) | | |
| C | 0.11 s | 0.003 s | |
| Java | 0.75 s | 0.05 / 0.25 s | **40** / 75 MB (heap 128 MB) |
| Kotlin | **4.9 s** (445 MB to compile) | 0.21 / 0.57 s | **56** / 92 MB |
| Python (PyPy) | 0.25 s | 0.08 / 0.18 s | **63** / 117 MB |

The static link alone is 0.08 s: **C++ compile time is the header**, which is why a precompiled header
(R2) is the biggest single lever.

**Not measured (the two biggest uncertainties)**: DOMjudge's own cost per judging (fetch, chroot, posting
results; assumed 1 s, pessimistic 2 s) and **per test case** (runguard, cgroup, the compare program, one API
call per result; assumed 0.25 s, pessimistic 0.5 s). Problem B multiplies the second by 30. The load test (R10)
measures both.

**One judging, C++ on the judge:**

| | typical | pessimistic | adversarial (every test near 1 s) |
|---|---|---|---|
| A accepted (10 tests) | ~9 s | ~14 s | ~23 s |
| **B accepted (30 tests)** | **~18 s** | **~27 s** | **~55 s** |
| Wrong answer (lazy evaluation stops at the first failing test) | 5-15 s | 8-25 s | |
| Time limit exceeded (killed at 1 s + 1 s overshoot) | +2 s on the failing test | | |

**Cold start**, per daemon and per problem: the first judging downloads the test data and builds the compare
program (assumed +5 s, pessimistic +10 s). More daemons means more cold judgings: without prewarming,
*adding* daemons makes the first verdicts slower (visible in the model's "observed" scenario).

**B alone breaks the latency target in the adversarial case**: 55 s of judging leaves nothing for the
queue. That is problem design, not capacity (R6).

## 4. Results: the queue model

`tools/capacity/judging_model.py`: 150 Monte-Carlo runs per point; c judgedaemons; FIFO; lazy evaluation;
retries fed back; idle daemons poll every ≤5 s; cold starts; profiles typical / pessimistic / adversarial
as in §3. All results: `tools/capacity/results-2026-12-10.jsonl`. Below: **queue wait p95 / worst wait p95 /
verdict p95, seconds**; ✓ meets the rush SLO (wait p95 ≤ 30, worst ≤ 60, verdict p95 ≤ 60).

**Today (c = 6):**

| Scenario, 70 teams | typical | pessimistic |
|---|---|---|
| observed | 5 / 5 / 25 ✓ | 5 / 5 / 38 ✓ |
| user (as asked) | 9 / 21 / 26 ✓ | 55 / 88 / 76 ✗ |
| **burst** | **98 / 120 / 111 ✗** | **221 / 257 / 240 ✗**, drains in ~21 min |

So today's judge copes with real-contest rates and fails a burst start: verdicts of 2-4 minutes, the queue
gone only after ~20 minutes. That matches "the servers are dying in the first ten minutes".

**Design point: burst, 70 teams, pessimistic**:

| c | without precompiled header | with precompiled header |
|---|---|---|
| 8 | 128 / 154 / 148 ✗ | 88 / 112 / 107 ✗ |
| 10 | 74 / 93 / 96 ✗ | 47 / 62 / 67 ✗ |
| 12 | 42 / 55 / 65 ✗ | **25 / 36 / 46 ✓** |
| 16 | **17 / 28 / 41 ✓** | 9 / 18 / 36 ✓ |
| 20 | 6 / 16 / 39 ✓ | 5 / 10 / 36 ✓ |

**Margins checked on top:**

| Check | without PCH | with PCH |
|---|---|---|
| design point | 16 | 12 |
| **+ one judgehost VM lost (N+1: 2 daemons)** | **18** | **14** |
| 105 teams, burst, typical | 16 ✓ (12/22/28) | 12 ✓ (17/27/30) |
| 105 teams, burst, pessimistic | 20 ✓ (27/38/51) | 16 ≈ (35/45/56: wait p95 just over) |
| adversarial (every accepted run near the limit) | 24+ still ✗ | 24 ✓ only at 70 teams |

**Expected case (B shuffled, minutes 6-12), 70 teams, pessimistic:** c=8 without PCH
26 / 47 / 49 and with PCH 14 / 31 / 38. Both pass the original checks. The earlier label
that 26 s exceeded the 30 s bound was incorrect. At
105 teams it needs 12 without, 10 with (before N+1). Today's 6: 102 / 136 / 124 ✗ (52 / 80 / 73 with PCH).

The adversarial case is not designed for: it is answered by the jury's budget (R6), and an accepted easy
solution near 1 s on every test is rare.

## 5. Original sizing assumptions (superseded)

| Resource | Have | Need | Why |
|---|---|---|---|
| **Judging CPUs** (isolated, one daemon each) | 6 (3 VMs x 2) | **recommended: 14 with R2, 18 without** (7 or 9 VMs x 2): the burst + N+1. **Minimum: 10 with R2, 12 without** (5 or 6 VMs): the shuffled case + N+1, no margin for A and B together | §4 |
| Judgehost VM shape | 4 vCPU (2 judging + 2 housekeeping), 8 GB | same | 2 compiles in flight: g++ 358 MB, kotlinc 445 MB, runs ≤ 256 MB each, plus the chroot's page cache; today 1.7 GB used |
| Judgehost CPU | Broadwell E5 v4, AVX2, no AVX-512 | **same model on every judgehost**, vCPUs that are **whole cores, not hyperthread siblings**, not shared with other VMs | fairness: the same program must get the same time on every daemon (ask the hypervisor admin; not visible from inside) |
| DOMserver (acm1) | 4 vCPU, 8 GB | **8 vCPU, 16 GB** (estimate, confirm in R10) | 16 daemons post one result per test: ~25-40 requests/s at the peak, plus 70 team pages and clarification polls (~6-10/s); at 30-100 ms of PHP each this is 1.5-4 cores; aim for ≤ 50% at the peak |
| PHP-FPM workers | 40 | 40 (check in R10) | ≥ concurrent requests at the peak with margin |
| vm.acm5 (backups, API) | as is | as is | load-tested 2026-12-09: 70 teams at once, no failure |
| Network | lab ports 10/100 | as is | submissions are KB; 70 problem PDFs at the start ≈ 70 MB |

### The proposal for the hosts (2026-12-10)

The VMs run on four VMware ESXi 7.0.3 servers with vSAN on hard disks: three DL380 Gen9 (one with 2x E5-2690 v4,
28 cores; two with 2x E5-2687W v4, 24 cores each) and one DL380 Gen10 (2x Gold 6148, 40 cores). **One judgehost
per Gen9 server, each 8 vCPU (6 judging + 2 housekeeping) and 16 GB**, Latency Sensitivity High with all CPU
and memory reserved (each vCPU gets a physical core of its own, its hyperthread left idle): **18
judgedaemons**, one CPU family, no AVX-512. A server lost leaves 12, which can miss the burst limits in the revised model. The
DOMserver (8 vCPU, 16 GB, 80 GB disk) and vm.acm5 stay on the Gen10 server; DOMjudge does not move to vm.acm5.
The step-by-step guide for the university's IT staff is kept outside this repository. Fallbacks: 6 vCPU and
12 GB per judgehost if a server lacks 8 free cores (15 daemons); two 4-vCPU judgehosts per server if 6 daemons
in one VM show lock contention in R10. **vSAN on hard disks** puts every test result's database write and every
judging's files on slow storage: judging directories on tmpfs (the 16 GB) and MariaDB's
`innodb_flush_log_at_trx_commit=2` (loses up to 1 s of writes if acm1 crashes), both to be measured in R10.

## 6. Original proposals and tradeoffs (December 10)

| # | What | Gain | Cost / risk |
|---|---|---|---|
| R1 | **More judgehosts**: +4 VMs (with R2) or +6 (without), today's shape, same CPU model; at least +2 / +3 | the SLO at the design point, N+1 | hypervisor capacity; each VM needs the deploy (images ~1 GB via the mirror, AUT portal) |
| R2 | **Precompiled `bits/stdc++.h`** installed by [Ansible](domjudge.md#precompiled-c-header) | Original build VM C++ compile 3.75 → 1.36 s | Rebuild on toolchain changes. Preceding code, compiler options or macros may prevent reuse. See [compiler checks](judgehost-replay.md#compiler-checks) for tested outcomes. |
| R3 | **Prewarm** at T−20 min: the jury submits its solutions to every problem, at least as many copies as daemons, so every daemon judges every problem once | removes cold starts from the first verdicts | 10 minutes of a staff member; a checklist line |
| R4 | **Team page refresh 30 s → 10 s** (hard-coded in DOMjudge's `Team/MiscController.php`: a commit in our fork) | verdict seen up to 20 s sooner (p95 −20 s) | ~5 requests/s more on acm1 |
| R5 | **Memory limits ≥ 256 MB.** 32 MB: every Java and Kotlin submission becomes an `internal error` (DOMjudge reserves 128 MB for the JVM, the heap goes negative) and PyPy cannot start (63 MB). Minimum for all languages: ~192 MB | no mass judging errors and rejudges | none; if a low limit is wanted, say which languages can meet it |
| R6 | **The jury's budget**: worst accepted judging ≤ 30 s. B: 30 tests x (1 s + 0.5 s) ≈ 48-55 s. Merge B's tests into fewer files (several cases per file) or accept B as the slow one | B's judging from ~18 s to ~8 s typical | the input format must allow several cases per file |
| R7 | Retain acm1 at 4 vCPU / 8 GB pending R10 | The demo did not saturate acm1 | Measure again at full worker count before resizing |
| R8 | **Measure the SLIs** (README item 15): queue depth and the oldest pending submission's age (DOMjudge's API), judging duration, judgehost last poll, acm1 CPU and PHP-FPM busy workers. **Alerts:** oldest pending > 60 s, a judgehost silent > 60 s, FPM > 80% busy | breaches seen in seconds, not from clarifications | Prometheus + Grafana on acm5 (item 15); a small exporter for DOMjudge's API |
| R9 | **Runbook for a breach**: spare judgehost VMs deployed and powered off (cold standby, registered in DOMjudge), start them; an announcement ready to send: "The judging queue is about N minutes. Penalty time counts from the moment you submit." | uncertainty removed (Maister), capacity in minutes | 1-2 VMs' disk; a text |
| R10 | **Load test as the go/no-go gate** (README item 4): the burst scenario replayed against DOMjudge with 70 test teams and the language mix; measure per-judging and per-test overhead, acm1's CPU and FPM; recalibrate this model with the measured numbers | turns the two estimates into measurements | needs a DOMjudge deployment (the WF 2026 judge, item 1) and a few hours |
| R11 | Time each judgehost with the jury's solutions; if one differs by more than ~5%, take it out of judging | fairness | minutes, during R3 |

**Also worth worrying about**, not capacity but the same ten minutes:
- **Rejudges.** A wrong test file or checker found at minute 15 means rejudging every A submission: the
  rush again (~245 judgings, all queued at once: ~4 minutes of judging at 14 daemons, longer at once than any
  contest arrival). Prewarm and the jury's checks (R3, R5) are what
  prevent it.
- **acm1 is a single point of failure**: DOMserver and database on one VM, backups every 15 minutes (RPO
  15 min), restore never rehearsed (RTO unknown). A restore drill before the contest.
- **We do not know what failed last year.** Without metrics (R8) the next failure will be just as
  unexplained.

## 7. How to rerun

```sh
cd tools/capacity
python3 judging_model.py typical            # one profile, scenarios observed/user/burst; JSON lines: p50/p95/p99,
                                            # wait_p95, drain, ...; "shuffled": call study("shuffled", ...)
python3 scoreboard_rush.py scoreboard.html  # a published ICPC scoreboard (att/min cells) -> the rush profile
./run.sh                                    # on a machine with the WF 2026 toolchain: compile/run timings
```

Change `judging_model.py`'s `PROFILES` when R10 gives measured overheads, and `TESTS` for other problems.
