"""Offline regression checks for the demo evidence and opening rush forecast."""
from datetime import datetime
import importlib.util
import json
from pathlib import Path
from statistics import mean
import subprocess
import sys
import unittest

CAPACITY = Path(__file__).resolve().parents[1] / 'tools/capacity'
sys.path.insert(0, str(CAPACITY))
import check_pch
import check_sizing
import rush_audit as audit
sys.path.pop(0)


def saved(prefix):
    return [json.loads(line) for line in
            (CAPACITY / f'{prefix}-2026-12-14.jsonl').read_text().splitlines()]


class MeasuredCapacityTests(unittest.TestCase):
    def test_replay_totals_and_identity(self):
        rows = [r for name in ('replay', 'six', 'pch') for r in audit.recorded(name)]
        ids = sorted(int(i) for row in rows for i in row['posts'])
        self.assertEqual(ids, list(range(27, 280)))
        self.assertEqual(sum(r['ac'] for r in rows), 253)
        self.assertEqual(sum(r['runs'] for r in rows), 1810)
        for row in rows:
            self.assertEqual(row['ac'], len(row['posts']))
            self.assertTrue(all(audit.service_seconds(p) > 0 for p in row['posts'].values()))

    def test_followup_replay(self):
        rows = [r for r in saved('domserver-pch') if 'posts' in r]
        row, = rows
        self.assertEqual((row['language'], row['problem'], row['ac'], row['runs']),
                         ('cpp', 'boolfind', 30, 300))
        self.assertEqual(sorted(map(int, row['posts'])), list(range(280, 310)))
        posts = row['posts'].values()
        self.assertEqual(round(mean(map(audit.service_seconds, posts)), 2), 7.65)
        for key, expected in [('judge_start', 24.42), ('judge_end', 32.24)]:
            p95 = audit.percentile([datetime.fromisoformat(p[key]).timestamp() -
                                    p['sent_utc'] for p in posts])
            self.assertEqual(round(p95, 2), expected)

    def test_observed_and_legacy_matched_batches(self):
        for name, workers, lang, expected in [
            ('replay', 4, 'c', (6.63, 49.68, 39.87)),
            ('six', 6, 'c', (6.64, 29.65, 25.52)),
            ('six', 6, 'cpp', (9.99, 45.95, 45.23)),
            ('pch', 6, 'cpp', (7.91, 34.85, 30.90)),
        ]:
            row, = [r for r in audit.recorded(name) if r['runs'] == 300 and
                    r.get('language', 'c') == lang and not r['public_reads']]
            posts = row['posts'].values()
            actual = mean(map(audit.service_seconds, posts))
            p95 = audit.percentile([datetime.fromisoformat(p['judge_end']).timestamp() -
                                    p['sent_utc'] for p in posts])
            _, model = check_sizing.replay(row, workers, 'typical', name == 'pch')
            self.assertEqual(tuple(round(x, 2) for x in (actual, p95, model)), expected)

    def test_calibration_and_holdout(self):
        fit = audit.calibration()
        self.assertAlmostEqual(fit['per_test'], .511, places=3)
        self.assertAlmostEqual(fit['cpp'] - fit['pch'], 2.081, places=3)
        self.assertLess(abs(fit['four_test_error']), .022)

    def test_compiler_evidence(self):
        for standard in ('gnu++20', 'gnu++23'):
            rows = {r['case']: r for r in saved('pch-check') if r['standard'] == standard}
            self.assertEqual(set(rows), set(check_pch.CASES))
            self.assertTrue(rows['first']['hit'])
            self.assertFalse(rows['debug-containers']['hit'])
            self.assertFalse(rows['no-bits']['hit'])
            self.assertEqual({k for k, v in rows.items() if v['outcome'] == 'CE'},
                             {'target', 'compile-error'})
            pairs = [r for r in saved('pch-pairs') if r['standard'] == standard]
            self.assertEqual(len(pairs), 12)
            for i in range(1, 7):
                times = {r['tree']: r['seconds'] for r in pairs if r['pair'] == i}
                self.assertGreater(times['plain'], times['pch'])


class RushTests(unittest.TestCase):
    def test_priority_and_cutoff_match_domjudge(self):
        self.assertEqual(audit.priority(300.9, []), 300)
        self.assertEqual(audit.priority(300.9, [239]), 300)
        self.assertEqual(audit.priority(300.9, [240, 300]), 420)
        self.assertEqual(audit.priority(305, [420]), 421)

    def test_reproducible_workload_and_retries(self):
        plan = list(audit.plan(1, 'burst'))
        self.assertEqual(plan, list(audit.plan(1, 'burst')))
        self.assertEqual(len(plan), 140)
        self.assertEqual(len({(p['team'], p['problem']) for p in plan}), 140)
        for p in plan:
            attempts = p['attempts']
            self.assertLessEqual(len(attempts), 4)
            self.assertIsNone(attempts[-1]['retry_after_s'])
            for a in attempts[:-1]:
                self.assertNotEqual(a['verdict'], 'AC')
                self.assertTrue(30 <= a['retry_after_s'] <= 180)
        trace = audit.workload(1, 'burst')
        jobs = sum(len(p['attempts']) for p in plan)
        self.assertGreater(jobs, 140)
        for workers in (6, 18):
            self.assertEqual(audit.simulate(trace, workers, audit.calibration(), 'added', .5, 1)[-1],
                             jobs)

    @unittest.skipUnless(importlib.util.find_spec('requests'), 'live rehearsal client needs requests')
    def test_generated_python_matches_the_requested_verdict(self):
        sys.path.insert(0, str(CAPACITY))
        try:
            from live_rehearsal import program
        finally:
            sys.path.pop(0)
        for verdict, status, output in [('AC', 0, '6'), ('WA', 0, '7'), ('RTE', 1, '')]:
            with self.subTest(verdict=verdict):
                result = subprocess.run([sys.executable, '-c', program('py', verdict, 1, False)],
                                        input='1 3\n1 2 3\n', text=True, capture_output=True, timeout=5)
                self.assertEqual((result.returncode, result.stdout.strip()), (status, output))

    def test_simultaneous_keeps_attempts_fixed(self):
        burst = audit.workload(2, 'burst')
        same = audit.workload(2, 'simultaneous')
        for (t, attempts), (s, other) in zip(burst, same):
            self.assertEqual(attempts, other)
            self.assertEqual(s, 240 if other[0].problem == 'A' else t)

    def test_pch_is_optional_and_cold_cost_paid_once(self):
        a = audit.Attempt(0, 'A', 'cpp', 'AC', 10, 30, 0, .6, 0, 1)
        fit = audit.calibration()
        self.assertAlmostEqual(audit.cost(a, fit, 'tiny', .5), 9.991, places=3)
        self.assertAlmostEqual(audit.cost(a, fit, 'tiny', .75), 7.909, places=3)
        trace = [(240, [a]), (241, [a])]
        cold = audit.simulate(trace, 1, fit, 'added', 1, 1)
        warm = audit.simulate(trace, 1, fit, 'added', 1, 1, warm=True)
        self.assertAlmostEqual(cold[3] - warm[3], 5)

    def test_limits_are_inclusive_and_each_contest_counts(self):
        ok = (30, 60, 60, 120, 75, 140)
        rows = [ok] * 100 + [(1, 61, 10, 70, 75, 140), (1, 5, 10, 20, 76, 140)]
        summary = audit.summarize(rows)
        self.assertEqual(summary['queue_or_verdict_misses'], 1)
        self.assertEqual(summary['including_refresh_misses'], 2)
        self.assertEqual(summary['p95_misses'], 0)
        self.assertEqual(summary['queue_max_misses'], 1)
        self.assertEqual(audit.percentile(list(range(1, 101))), 95)

    def test_saved_grid_and_reproduce_one_configuration(self):
        rows = saved('rush-audit')
        expected = {(scenario, *config) for scenario in audit.SCENARIOS
                    for config in audit.settings(scenario)}
        self.assertEqual(len(rows), len(expected))
        self.assertEqual({tuple(row[k] for k in ('scenario', 'profile', 'hits', 'workers', 'warm', 'fifo'))
                          for row in rows}, expected)
        for row in rows:
            self.assertEqual(row['trials'], 500)
            self.assertLessEqual(row['hard_limit_misses'], row['queue_or_verdict_misses'])
            self.assertLessEqual(row['queue_or_verdict_misses'], row['including_refresh_misses'])
        self.assertEqual(next(audit.study(500, ['simultaneous'])),
                         next(row for row in rows if row['scenario'] == 'simultaneous'))
