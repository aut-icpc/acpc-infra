"""Reproduce the sizing comparison without contacting the servers."""
from datetime import datetime
import json
from pathlib import Path
import random
from statistics import mean

import judging_model as model


def replay(row, workers, profile, pch):
    """Use actual arrival offsets, warm workers, all AC and the original service model."""
    rng = random.Random(1)
    times, durations = [], []
    for _ in range(150):
        free = [0.] * workers
        for post in row['posts'].values():
            arrival = post['start']
            i = min(range(workers), key=free.__getitem__)
            start = free[i] if free[i] > arrival else arrival + rng.uniform(0, 5)
            duration = model.service(rng, model.PROFILES[profile], row.get('language', 'c'),
                                     'AC', pch, False, 'A')
            free[i] = start + duration
            times.append(free[i] - arrival)
            durations.append(duration)
    return mean(durations), model.pct(times, 95)


def comparisons():
    for name, workers in [('replay', 4), ('six', 6), ('pch', 6)]:
        path = Path(__file__).with_name(f'domserver-{name}-2026-12-13.jsonl')
        for line in path.read_text().splitlines():
            row = json.loads(line)
            if row.get('runs') != 300 or row['public_reads']:
                continue
            observed = mean((datetime.fromisoformat(p['judge_end']) -
                             datetime.fromisoformat(p['judge_start'])).total_seconds()
                            for p in row['posts'].values())
            print(name, row.get('language', 'c'), 'mean judging, verdict p95')
            print('actual', round(observed, 2), round(model.pct([
                datetime.fromisoformat(p['judge_end']).timestamp() - p['sent_utc']
                for p in row['posts'].values()], 95), 2))
            for profile in ('typical', 'pessimistic'):
                print(profile, *(round(x, 2) for x in replay(row, workers, profile, name == 'pch')))


def sizing():
    # Sensitivity case. C judging times at 1, 4 and 10 tests include small runs.
    # Preserve the original language, program runtime, retry and cold-start assumptions.
    model.PROFILES['demo'] = dict(model.PROFILES['typical'], oj=1.4, ot=.51)
    for scenario in ('shuffled', 'burst'):
        for profile in ('typical', 'demo', 'pessimistic'):
            for pch in (False, True):
                print(scenario, profile, 'PCH' if pch else 'plain',
                      'workers / wait p95 / max wait p95 / verdict p95 / max verdict p95')
                for c in (6, 8, 9, 10, 11, 12, 13, 14, 15, 16, 18):
                    d = model.study(scenario, 70, c, profile, pch, 30)
                    stats = [d[k] for k in ('wait_p95', 'wait_max_p95', 'p95', 'max_p95')]
                    ok = all(v <= limit for v, limit in zip(stats, (30, 60, 60, 120)))
                    print(c, *(round(v, 1) for v in stats), 'pass' if ok else 'fail')


if __name__ == '__main__':
    comparisons()
    sizing()
