"""Offline sensitivity study using recorded DOMjudge batches. No VM access."""
import argparse
from dataclasses import dataclass
from datetime import datetime
import heapq
import json
from math import ceil
from pathlib import Path
import random
from statistics import mean

import judging_model as original

HERE = Path(__file__).parent
TEAMS = 70
SCENARIOS = ('burst', 'shuffled', 'simultaneous')


def recorded(name):
    for line in (HERE / f'domserver-{name}-2026-12-13.jsonl').read_text().splitlines():
        row = json.loads(line)
        if 'posts' in row:
            yield row


def service_seconds(post):
    return (datetime.fromisoformat(post['judge_end']) -
            datetime.fromisoformat(post['judge_start'])).total_seconds()


def calibration():
    """Model the whole tiny-program service time. Do not attribute the slope to any one component."""
    def measured(name, problem, lang, tests):
        row, = [r for r in recorded(name) if r['problem'] == problem and
                r['language'] == lang and r['ac'] == 30 and r['runs'] == 30 * tests]
        return mean(map(service_seconds, row['posts'].values()))
    hello = measured('six', 'hello', 'c', 1)
    four = measured('six', 'fltcmp', 'c', 4)
    ten = measured('six', 'boolfind', 'c', 10)
    plain = measured('six', 'boolfind', 'cpp', 10)
    pch = measured('pch', 'boolfind', 'cpp', 10)
    per_test = (ten - hello) / 9
    return dict(per_test=per_test, c=hello - per_test, cpp=plain - 10 * per_test,
                pch=pch - 10 * per_test, four_test_error=hello + 3 * per_test - four)


@dataclass(frozen=True)
class Attempt:
    team: int
    problem: str
    language: str
    verdict: str
    cases: int
    delay: float
    refresh: float
    hit_draw: float
    runtime: float
    compile_noise: float


def workload(seed, scenario):
    """Use the same attempts, retries and random costs across worker counts and hit rates."""
    rng = random.Random(seed)
    trace = []
    for team in range(TEAMS):
        for problem in 'AB':
            if problem == 'A':
                arrival = rng.uniform(240, 360)
                if scenario == 'simultaneous':
                    arrival = 240.
            elif scenario != 'shuffled':
                arrival = rng.uniform(300, 480)
            else:
                arrival = rng.uniform(360, 720)
            lang = original.pick(rng, original.LANG)
            hit_draw = rng.random()
            attempts = []
            for k in range(original.MAX_TRIES):
                probability = original.P_AC_RETRY if k else original.P_AC_FIRST
                result = 'AC' if rng.random() < probability else original.pick(rng, original.NONAC)
                cases = original.TESTS[problem]
                if result != 'AC':
                    cases = 0 if result == 'CE' else rng.randint(1, cases)
                runtime = sum(rng.uniform(*original.RUN_OK[lang])
                              for _ in range(cases - int(result == 'TLE')))
                attempts.append(Attempt(team, problem, lang, result, cases, rng.uniform(30, 180),
                                        rng.random(), hit_draw, runtime, rng.uniform(.9, 1.15)))
                if result == 'AC':
                    break
            trace.append((arrival, attempts))
    return trace


def plan(seed, scenario):
    """Offline rehearsal inputs. Schedule retries relative to the preceding real verdict."""
    for at, attempts in sorted(workload(seed, scenario), key=lambda t: t[0]):
        first = attempts[0]
        yield dict(team=first.team + 1, problem=first.problem, language=first.language,
                   first_second=round(at, 3), cpp_draw=first.hit_draw if first.language == 'cpp' else None,
                   attempts=[dict(verdict=a.verdict, tests=a.cases,
                                  retry_after_s=round(a.delay, 3) if k+1 < len(attempts) else None)
                             for k, a in enumerate(attempts)])


def cost(job, fit, profile, hits):
    """First two cases anchor C/C++ to the observed 10-test means. Slow uses legacy estimates."""
    lang = job.language
    use_pch = lang == 'cpp' and job.hit_draw < hits
    compile_cost = original.COMPILE_PCH_CPP if use_pch else original.COMPILE[lang]
    if profile == 'pessimistic':
        fixed = 2 + 1.25 * compile_cost * job.compile_noise
        case_time = .50
        extra = 1.25 * job.runtime
    else:
        if lang in ('cpp', 'c'):
            fixed = fit['pch' if use_pch else lang]
        else:
            fixed = fit['c'] + 1.10 * (compile_cost * job.compile_noise - original.COMPILE['c'])
        case_time = fit['per_test']
        # The fitted slope already contains tiny program execution. Vary *additional* time.
        extra = 0 if profile == 'tiny' and lang in ('cpp', 'c') else 1.10 * job.runtime
    return fixed + job.cases * case_time + extra + (original.HARD if job.verdict == 'TLE' else 0)


def percentile(values, p=95):
    return sorted(values)[ceil(len(values) * p / 100) - 1]


def priority(t, existing):
    # DOMJudgeService::maybeCreateJudgeTasks, equal contest/priority, whole seconds.
    recent = [p for p in existing if p >= int(t) - 60]
    return int(max(max(recent, default=0) + 1, t + 60 * len(recent)))


def simulate(trace, workers, fit, profile, hits, seed, warm=False, fifo=False, refresh_s=30):
    """Dispatch one judging at a time per worker. Retries depend on actual completion."""
    rng = random.Random(seed + 500000)
    arrivals = [(at, i, 0) for i, (at, _) in enumerate(trace)]
    heapq.heapify(arrivals)
    # Idle polling is staggered, capped at five seconds. A finishing worker polls immediately.
    first = min(arrivals)[0]
    free = [(first + rng.uniform(0, 5), w) for w in range(workers)]
    intervals = [5.] * workers
    heapq.heapify(free)
    seen = [set() for _ in free]
    outstanding = [[] for _ in range(TEAMS)]
    queued, completed = [], []
    waits, verdicts, screen = [], [], []
    while arrivals or queued:
        now, worker = heapq.heappop(free)
        while arrivals and arrivals[0][0] <= now:
            at, i, k = heapq.heappop(arrivals)
            while completed and completed[0][0] <= at:
                _, team, rank = heapq.heappop(completed)
                outstanding[team].remove(rank)
            team = trace[i][1][k].team
            rank = at if fifo else priority(at, outstanding[team])
            outstanding[team].append(rank)
            heapq.heappush(queued, (rank, at, i, k))
        if not queued:
            # Skip whole idle poll intervals when there is no work for any worker.
            gap = arrivals[0][0] - now
            interval = intervals[worker]
            delay = interval if interval < 5 else ceil(gap / 5) * 5
            intervals[worker] = min(5, 2 * interval)
            heapq.heappush(free, (now + delay, worker))
            continue
        rank, at, i, k = heapq.heappop(queued)
        job = trace[i][1][k]
        duration = cost(job, fit, profile, hits)
        if not warm and job.problem not in seen[worker]:
            duration += 10 if profile == 'pessimistic' else 5
            seen[worker].add(job.problem)
        intervals[worker] = .1
        end = now + duration
        heapq.heappush(free, (end, worker))
        heapq.heappush(completed, (end, job.team, rank))
        if k + 1 < len(trace[i][1]):
            heapq.heappush(arrivals, (end + job.delay, i, k + 1))
        waits.append(now - at)
        verdicts.append(end - at)
        screen.append(end - at + job.refresh * refresh_s)
    return (percentile(waits), max(waits), percentile(verdicts), max(verdicts),
            percentile(screen), len(waits))


def summarize(outcomes):
    waits, maxw, verdicts, maxv, screen, counts = zip(*outcomes)
    misses = [w > 30 or mw > 60 or v > 60 or mv > 120 for w, mw, v, mv, _, _ in outcomes]
    return dict(trials=len(outcomes), mean_jobs=round(mean(counts), 2),
                median_wait_p95=round(percentile(waits, 50), 2),
                median_verdict_p95=round(percentile(verdicts, 50), 2),
                tail_wait_p95=round(percentile(waits), 2),
                tail_verdict_p95=round(percentile(verdicts), 2),
                queue_or_verdict_misses=sum(misses),
                queue_p95_misses=sum(w > 30 for w in waits),
                queue_max_misses=sum(w > 60 for w in maxw),
                verdict_p95_misses=sum(v > 60 for v in verdicts),
                verdict_max_misses=sum(v > 120 for v in maxv),
                p95_misses=sum(w > 30 or v > 60 for w, v in zip(waits, verdicts)),
                hard_limit_misses=sum(w > 60 or v > 120 for w, v in zip(maxw, maxv)),
                including_refresh_misses=sum(m or s > 75 for m, s in zip(misses, screen)))


def settings(scenario):
    if scenario == 'simultaneous':
        for profile in ('added', 'pessimistic'):
            for warm in (False, True):
                for workers in (6, 12, 14, 18, 21):
                    yield profile, .5, workers, warm, False
        return
    if scenario == 'shuffled':
        for profile in ('added', 'pessimistic'):
            for hits in (1, .5):
                for workers in (6, 8, 10, 12):
                    yield profile, hits, workers, False, False
        return
    for profile in ('tiny', 'added', 'pessimistic'):
        for hits in ((1,) if profile == 'tiny' else (1, .75, .5, 0)):
            for workers in (6, 8, 10, 11, 12, 13, 14, 15, 16, 18, 21):
                yield profile, hits, workers, False, False
    # How much do the queue policy and warming the machines matter?
    for workers in (10, 12, 14, 15, 18):
        for profile in ('added', 'pessimistic'):
            yield profile, 1, workers, False, True
            for hits in (1, .5):
                yield profile, hits, workers, True, False


def study(reps, scenarios=SCENARIOS, contest=False):
    fit = calibration()
    for scenario in scenarios:
        traces = [workload(seed, scenario) for seed in range(1, reps+1)]
        configs = settings(scenario)
        if contest:
            configs = [(profile, .5, n, warm, False) for n in (9, 6)
                       for profile in ("added", "pessimistic") for warm in (True, False)]
        for profile, hits, workers, warm, fifo in configs:
            outcomes = [simulate(t, workers, fit, profile, hits, s, warm, fifo, 10 if contest else 30)
                        for s, t in enumerate(traces, 1)]
            yield dict(scenario=scenario, profile=profile, hits=hits,
                       workers=workers, warm=warm, fifo=fifo, **summarize(outcomes))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--contest', action='store_true',
                        help='Nine workers, or six after losing one VM. 10s refresh, 50%% PCH hits.')
    parser.add_argument('--trials', type=int, default=500)
    parser.add_argument('--scenario', choices=SCENARIOS)
    parser.add_argument('--trace-seed', type=int, help='Print one rehearsal plan instead of simulating')
    args = parser.parse_args()
    if args.trials < 1:
        parser.error('trials must be positive')
    if args.trace_seed is not None:
        points = plan(args.trace_seed, args.scenario or 'burst')
    else:
        points = study(args.trials, [args.scenario] if args.scenario else SCENARIOS, args.contest)
    for point in points:
        print(json.dumps(point), flush=True)
