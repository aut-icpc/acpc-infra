#!/usr/bin/env python3
"""Monte-Carlo discrete-event model of DOMjudge judging during the opening rush.

c judgedaemons (one per isolated CPU), FIFO approximation (see rush_audit.py for team priority), lazy evaluation,
feedback: a non-AC verdict makes the team resubmit after a think time, so slow verdicts delay retries.
Service time per judging = pickup + per-judging overhead + compile + per-test (overhead + run) [+ cold start].
Measured inputs (build VM, same gcc-14/OpenJDK 21.0.8/kotlinc 1.9.24/PyPy 7.3.18, scaled by the judgehost
CPU probe): see the design doc. Unmeasured DOMjudge overheads carry ranges.
"""
import random, heapq, statistics, sys, json

LANG = [("cpp", .85), ("py", .08), ("java", .05), ("kt", .01), ("c", .01)]
COMPILE = {"cpp": 3.75, "c": 0.11, "py": 0.25, "java": 0.75, "kt": 4.9}   # build VM, warm
COMPILE_PCH_CPP = 1.36
RUN_OK = {"cpp": (0.005, 0.30), "c": (0.005, 0.30), "py": (0.10, 0.80), "java": (0.10, 0.60), "kt": (0.25, 0.80)}

PROFILES = {
    # cpu: judgehost / build VM time ratio; oj: per-judging overhead; ot: per-test overhead; cold: first
    # judging of the problem on a daemon (testcase download, compare program build, cold caches)
    "typical":     dict(cpu=1.10, oj=1.0, ot=0.25, cold=5.0, near_tl=False),
    "pessimistic": dict(cpu=1.25, oj=2.0, ot=0.50, cold=10.0, near_tl=False),
    "adversarial": dict(cpu=1.25, oj=2.0, ot=0.50, cold=10.0, near_tl=True),  # every correct run ~0.9 s/test
}
TESTS = {"A": 10, "B": 30}; TL, HARD = 1.0, 2.0   # A: 10 tests, B: 30 tests; 1 s, killed at 1 s + 1 s overshoot
P_AC_FIRST, P_AC_RETRY, MAX_TRIES = 0.52, 0.60, 4
# non-AC split (assumption): WA .58, TLE .15, RTE .12, CE .15
NONAC = [("WA", .58), ("TLE", .15), ("RTE", .12), ("CE", .15)]

def pick(r, table):
    x = r.random(); a = 0
    for k, p in table:
        a += p
        if x < a: return k
    return table[-1][0]

def service(r, prof, lang, verdict, pch, cold, prob):
    f = prof["cpu"]
    comp = (COMPILE_PCH_CPP if (pch and lang == "cpp") else COMPILE[lang]) * f * r.uniform(0.9, 1.15)
    t = prof["oj"] + comp + (prof["cold"] if cold else 0)
    if verdict == "CE": return t
    lo, hi = RUN_OK[lang]
    run_ok = lambda: (0.9 if prof["near_tl"] else r.uniform(lo, hi)) * (f if lang in ("cpp", "c") else f)
    if verdict == "AC": n = TESTS[prob]
    else: n = r.randint(1, TESTS[prob])
    for i in range(n):
        last = (i == n - 1)
        if last and verdict == "TLE": t += prof["ot"] + HARD
        else: t += prof["ot"] + run_ok()
    return t

def arrivals_first(r, scen, teams):
    """(time, problem) of every team's first try at A and at B"""
    if scen == "observed":   # ICPC East Division 2026: busiest 10 min, all problems, 268 subs / 258 teams; half A, half B
        n = int(round(268 / 258 * teams)); return sorted((r.uniform(0, 600), r.choice("AB")) for _ in range(n)), False
    if scen == "user":       # every team tries A within the first 10 min and B within minutes 2-12
        return sorted([(r.uniform(0, 600), "A") for _ in range(teams)] + [(r.uniform(120, 720), "B") for _ in range(teams)]), True
    if scen == "burst":      # trivial A and B: all first tries at A in minutes 4-6, at B in minutes 5-8
        return sorted([(r.uniform(240, 360), "A") for _ in range(teams)] + [(r.uniform(300, 480), "B") for _ in range(teams)]), True
    if scen == "shuffled":   # A as in burst; B is easy but somewhere in the set: first tries spread over minutes 6-12
        return sorted([(r.uniform(240, 360), "A") for _ in range(teams)] + [(r.uniform(360, 720), "B") for _ in range(teams)]), True
    raise SystemExit(scen)

def run(r, scen, teams, c, prof, pch, refresh):
    first, feedback = arrivals_first(r, scen, teams)
    ev = []  # (time, seq, team, try)
    seq = 0
    for i, (t, p) in enumerate(first): heapq.heappush(ev, (t, seq, p, 1)); seq += 1
    free = [0.0] * c; warm = [set() for _ in range(c)]
    lat, seen, qmax, done_t, waits = [], [], 0, 0, []
    queue_end = []  # completion times, to compute queue length at arrivals
    while ev:
        t, _, prob, k = heapq.heappop(ev)
        lang = pick(r, LANG)
        verdict = "AC" if r.random() < (P_AC_FIRST if k == 1 else P_AC_RETRY) else pick(r, NONAC)
        j = min(range(c), key=lambda i: free[i])
        start = max(t, free[j])
        if free[j] <= t: start += r.uniform(0, 5)         # idle daemon polls every few seconds
        s = service(r, prof, lang, verdict, pch, prob not in warm[j], prob); warm[j].add(prob)
        free[j] = start + s
        L = free[j] - t
        lat.append(L); seen.append(L + r.uniform(0, refresh)); done_t = max(done_t, free[j]); waits.append(start - t)
        if feedback and verdict != "AC" and k < MAX_TRIES:
            heapq.heappush(ev, (free[j] + r.uniform(30, 180), seq, prob, k + 1)); seq += 1
    return lat, seen, done_t, len(lat), waits

def pct(a, p): a = sorted(a); return a[min(len(a) - 1, int(p / 100 * len(a)))]

def study(scen, teams, c, prof, pch, refresh, reps=150, seed=1):
    r = random.Random(seed)
    L, S, mx, drain, n, W, WM = [], [], [], [], [], [], []
    for _ in range(reps):
        lat, seen, d, k, w = run(r, scen, teams, c, PROFILES[prof], pch, refresh)
        L += lat; S += seen; mx.append(max(lat)); drain.append(d); n.append(k); W += w; WM.append(max(w))
    return dict(p50=pct(L, 50), p95=pct(L, 95), p99=pct(L, 99), max_p95=pct(mx, 95), seen_p95=pct(S, 95),
                subs=statistics.mean(n), drain=pct(drain, 95) / 60, wait_p95=pct(W, 95), wait_max_p95=pct(WM, 95))

if __name__ == "__main__":
    PROFS = sys.argv[1:] or ["typical", "pessimistic", "adversarial"]
    out = []
    for scen in ("observed", "user", "burst"):
        for teams in (70, 105):
            for prof in PROFS:
                for pch in (False, True):
                    for c in (4, 6, 8, 10, 12, 16, 20, 24):
                        d = study(scen, teams, c, prof, pch, 30)
                        d.update(scen=scen, teams=teams, prof=prof, pch=pch, c=c); out.append(d)
                        print(json.dumps(d), flush=True)
