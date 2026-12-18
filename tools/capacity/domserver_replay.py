"""Bounded replay on the expired test demo. Leaves submissions in its database."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import subprocess
import time

from domserver_probe import MIX, get, session, snapshot, target

DEMO = 'contests/demo/'
SHA = 'aab369aba5f61fc4cc8ee68c0ac4ee336103a31bb0eab54a2b73417716813424'


def emit(**data):
    print(json.dumps(data), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--submit-demo', action='store_true', required=True)
    parser.add_argument('--vault-file', required=True)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--cpp-only', action='store_true', help='Repeat only the 30 C++ submissions')
    modes.add_argument('--compare', action='store_true',
                        help='Run the six-worker C and C++ comparison instead of the original probe')
    args = parser.parse_args()
    base, ca, ssh = target()
    sources = {
        'hello': b'#include <stdio.h>\nint main(void){puts("Hello world!");}\n',
        'boolfind': subprocess.check_output([
            'git', '-C', '../domjudge-2026', 'show',
            '9.0.2-acpc.2:example_problems/boolfind/submissions/accepted/boolfind-test-correct.c'])
    }
    if hashlib.sha256(sources['boolfind']).hexdigest() != SHA:
        raise RuntimeError('Unexpected sample source')
    if args.compare or args.cpp_only:
        for name, file, digest in [
            ('cpp', 'boolfind/submissions/accepted/boolfind-test-correct.cc',
             '61266580c5b6bfccdb971e77f681a619b7ae29e2b4e1a62d192bc2400f88ea8c'),
            ('fltcmp', 'fltcmp/submissions/accepted/fltcmp-test-correct.c',
             'd21219811bc90ee41a96498c29ab932a2aff13268171951ef1aca3f7f2dd1649')]:
            code = subprocess.check_output(['git', '-C', '../domjudge-2026', 'show',
                                            '9.0.2-acpc.2:example_problems/' + file])
            if hashlib.sha256(code).hexdigest() != digest:
                raise RuntimeError('Unexpected comparison sample')
            sources[name] = code
        sources['cpp'] = b'#include <bits/stdc++.h>\n' + sources['cpp']
    pki = Path(os.environ.get('ACPC_PKI_DIR', '../acpc-pki'))
    client = session(ca)
    client.auth = ('admin', subprocess.check_output([
        'ansible-vault', 'view', '--vault-id', 'acpc-pki@' + args.vault_file,
        pki / 'domjudge-admin.vault']).decode().strip())

    contests = get(base, ca, 'contests')
    if len(contests) != 1 or contests[0]['id'] != 'demo' or contests[0]['name'] != 'Demo contest':
        raise RuntimeError('Expected only the demo contest')
    end = datetime.fromisoformat(contests[0]['end_time'])
    start = datetime.fromisoformat(contests[0]['start_time'])
    if end >= datetime.now(timezone.utc) or end - start < timedelta(hours=2):
        raise RuntimeError('Expected the expired demo')
    problems = {p['id']: p['test_data_count'] for p in get(base, ca, DEMO + 'problems')}
    teams = get(base, ca, DEMO + 'teams')
    hosts = get(base, ca, 'judgehosts')
    if (len(teams) > 5 or problems.get('boolfind') != 10 or problems.get('hello') != 1
            or any(j['judgement_type_id'] is None for j in get(base, ca, DEMO + 'judgements'))):
        raise RuntimeError('Unexpected demo data or pending judging')
    if args.compare or args.cpp_only:
        online = [h for h in hosts if h['enabled'] and time.time()-float(h['polltime'] or 0) < 60]
        if len(online) != 6 or not teams[0]['hidden'] or problems.get('fltcmp') != 4:
            raise RuntimeError('Comparison requires six live workers and a hidden demo team')
    team = teams[0]['id']
    emit(teams=len(teams), hosts_enabled=sum(bool(h['enabled']) for h in hosts),
         start=start.isoformat(), version=get(base, ca, 'info')['domjudge']['version'])

    def batch(problem, count, offset, reads=False, language='c'):
        code = sources['cpp'] if language == 'cpp' else sources[problem]
        samples = [snapshot(proc)]
        begin = time.monotonic()
        posts = {}
        polls = 0
        requests = []
        for i in range(count):
            # Use the API writer's replay timestamp. Never change the contest clock.
            when = start + timedelta(minutes=45, seconds=offset + i)
            stamp = time.monotonic()
            response = client.post(base + DEMO + 'submissions', timeout=10, allow_redirects=False,
                                   data=dict(problem=problem, language=language, team_id=team,
                                             time=when.isoformat()),
                                   files={'code[]': ('probe.' + language, code, 'text/plain')})
            if response.status_code not in (200, 201):
                raise RuntimeError(f'Submit returned {response.status_code}')
            sid = response.json()['id']
            posts[sid] = dict(sent_utc=time.time() - (time.monotonic() - stamp), start=stamp - begin, post_ms=1000 * (time.monotonic()-stamp))
            if i == 0:
                emit(batch=problem, first=sid, planned=count)
            if time.monotonic() - stamp > 2:
                raise RuntimeError('Slow submission, stopped')
        next_poll = time.monotonic()
        next_read = next_poll
        while time.monotonic() - begin < 120:
            now = time.monotonic()
            if now >= next_poll:
                rows = get(base, ca, DEMO + 'judgements')
                polls += 1
                items = [j for j in rows if j['submission_id'] in posts and j['valid']]
                for j in items:
                    if j['judgement_type_id'] and j['judgement_type_id'] != 'AC':
                        raise RuntimeError('Unexpected verdict: ' + j['judgement_type_id'])
                samples.append(snapshot(proc))
                if len(items) == count and all(j['judgement_type_id'] == 'AC' for j in items):
                    break
                a, b = samples[max(0, len(samples)-4)], samples[-1]
                if b['t']-a['t'] >= 2 and (b['busy']-a['busy'])/(b['t']-a['t']) > .85*b['vcpus']:
                    raise RuntimeError('CPU guard reached')
                next_poll = now + 1
            if reads and now >= next_read:
                for future in requests[-4:]:
                    if future.done():
                        future.result()
                if len(requests) >= 4 and not requests[-4].done():
                    raise RuntimeError('Read backlog')
                requests.append(pool.submit(get, base, ca, DEMO + MIX[len(requests) % 4]))
                next_read = max(next_read + .125, time.monotonic())
            time.sleep(.005 if reads else .05)
        else:
            raise RuntimeError('Timed out waiting for verdicts')
        for future in requests:
            future.result()
        ids = {j['id'] for j in items}
        runs = [r for r in get(base, ca, DEMO + 'runs') if r['judgement_id'] in ids]
        for j in items:
            posts[j['submission_id']].update(judge_start=j['start_time'], judge_end=j['end_time'])
        emit(problem=problem, language=language, ac=count, runs=len(runs), polls=polls, public_reads=len(requests),
             posts=posts, samples=samples)
        if len(runs) != count * problems[problem]:
            raise RuntimeError('Unexpected run count')

    with subprocess.Popen(ssh, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        with ThreadPoolExecutor(max_workers=4) as pool:
            if args.cpp_only:
                batch('boolfind', 30, 246, language='cpp')
            elif args.compare:
                batch('boolfind', 6, 120)
                batch('hello', 30, 126)
                batch('fltcmp', 30, 156)
                batch('boolfind', 30, 186)
                batch('boolfind', 30, 216, language='cpp')
            else:
                batch('boolfind', 1, 0)
                batch('boolfind', 6, 1)
                for problem, offset, reads in [('hello', 7, False), ('boolfind', 37, False),
                                               ('boolfind', 67, True)]:
                    before = snapshot(proc)
                    time.sleep(15)
                    emit(idle=[before, snapshot(proc)])
                    batch(problem, 30, offset, reads)
        proc.stdin.close()
        if proc.wait(timeout=10):
            raise RuntimeError('SSH sampler failed')


if __name__ == '__main__':
    main()
