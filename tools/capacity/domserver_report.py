"""Summarize domserver_probe.py and domserver_replay.py JSONL files offline."""
import json
import math
import sys
from datetime import datetime, timezone


def p95(values):
    return sorted(values)[math.ceil(.95 * len(values)) - 1]


def delta(a, b, field):
    return b[field] - a[field]


def cores(a, b, field):
    return delta(a, b, field) / delta(a, b, 't')


def report(row):
    samples = row.get('samples', row.get('idle'))
    if not samples:
        return
    a, b = samples[0], samples[-1]
    duration = delta(a, b, 't')
    peak = max(cores(l, r, 'busy') for l, r in zip(samples, samples[1:]))
    writes = delta(a, b, 'writes')
    start = datetime.fromtimestamp(a['utc'], timezone.utc).strftime('%H:%M:%S')
    print(start, row.get('problem', str(row.get('rate', 0)) + 'rps'),
          f'{duration:.2f}s', *(f'{name}={cores(a,b,name):.3f}' for name in
                               ['app', 'db', 'tls', 'busy', 'iowait']),
          f'peak={peak:.3f}', f'min_avail={min(s["available_kib"] for s in samples)/2**20:.2f}GiB',
          f'writes={writes}', f'avg_write_ms={delta(a,b,"write_ms")/writes:.2f}' if writes else '')
    if 'latency_ms' in row:
        print('  ', row['count'], 'reads, skipped', row['skipped'], row['latency_ms'])
    if 'posts' in row:
        posts = row['posts'].values()
        times = [datetime.fromisoformat(p['judge_end']).timestamp()-p['sent_utc'] for p in posts]
        waits = [datetime.fromisoformat(p['judge_start']).timestamp()-p['sent_utc'] for p in posts]
        service = sum(t-w for t, w in zip(times, waits)) / len(times)
        print('  ', row['ac'], 'AC,', row['runs'], 'runs,', row['polls'], 'polls,',
              row['public_reads'], 'reads,',
              f'post_p95_ms={p95([p["post_ms"] for p in posts]):.1f}',
              f'start_p95_s={p95(waits):.2f}', f'mean_judging_s={service:.2f}',
              f'verdict_p95_s={p95(times):.2f}', f'max_s={max(times):.2f}')


for filename in sys.argv[1:]:
    with open(filename) as lines:
        for line in lines:
            report(json.loads(line))
