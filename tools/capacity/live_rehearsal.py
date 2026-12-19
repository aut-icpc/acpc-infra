#!/usr/bin/env python3
"""Exercise only uniquely named ACPC test contests. Write measurement records as JSON lines."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import heapq
from html.parser import HTMLParser
import io
import json
from pathlib import Path
import random
import re
import subprocess
import threading
import time
import zipfile

import requests
from domserver_probe import target, percentile
from rush_audit import plan

CASES = {'A': 10, 'B': 30, 'G': 20, 'H': 20}
COLORS = {'A': '#2864bf', 'B': '#278348', 'G': '#ce671b', 'H': '#9658a8'}
LANG = {'c': 'c', 'cpp': 'cpp', 'java': 'java', 'py': 'python3', 'kt': 'kotlin'}
FILES = {'c': 'main.c', 'cpp': 'main.cpp', 'java': 'Main.java', 'py': 'main.py', 'kt': 'main.kt'}
LOCAL = threading.local()


def emit(**row):
    print(json.dumps(row, separators=(',', ':')), flush=True)


def call(client, method, url, expected=(200,), **kwargs):
    response = client.request(method, url, timeout=15, allow_redirects=False, **kwargs)
    if response.status_code not in expected:
        path = url.split('/', 3)[-1]
        detail = ''
        if path == 'api/v4/contests' and method == 'POST':
            detail = response.json().get('message', '')
        raise RuntimeError(f'{method} {path} returned HTTP {response.status_code} {detail}')
    return response


def session(ca, auth=None):
    client = requests.Session()
    client.trust_env = False
    client.verify = ca
    client.auth = auth
    return client


def package(label, problem):
    name = f'{label} {problem}'
    blob = io.BytesIO()
    rng = random.Random(problem)
    with zipfile.ZipFile(blob, 'w', compression=zipfile.ZIP_DEFLATED) as z:
        z.writestr('problem.yaml', f'name: "{name}"\n')
        z.writestr('domjudge-problem.ini',
                   f'externalid = "{label}-{problem.lower()}"\nshort-name = "{problem}"\n'
                   f'color = "{COLORS[problem]}"\ntimelimit = {5 if problem in "GH" else 1}\n')
        for case in range(1, CASES[problem] + 1):
            values = [rng.randrange(100_000) for _ in range((2500 if problem == 'A' else 15000) + 60 * case)]
            folder = 'sample' if case == 1 else 'secret'
            file = f'data/{folder}/{case:03d}'
            z.writestr(file+'.in', f'{case} {len(values)}\n'+' '.join(map(str, values))+'\n')
            z.writestr(file+'.ans', f'{sum(values)}\n')
    return blob.getvalue()


def program(language, verdict, case, use_pch):
    if verdict == 'CE':
        return 'public class Main { invalid;' if language == 'java' else '}}} invalid source'
    wrong = str(case if verdict == 'WA' else -1)
    if language in ('c', 'cpp'):
        header = '#include <bits/stdc++.h>\n' if language == 'cpp' and use_pch else '#include <stdio.h>\n'
        special = f'if (test == {case}) '+({'RTE': '{ return 1; }', 'TLE': '{ for (;;) {} }'}[verdict]) if verdict in ('RTE','TLE') else ''
        return header + f'''
int main(void) {{
    int test, size, number;
    long long total = 0;
    if (scanf("%d%d", &test, &size) != 2) return 1;
    {special}
    for (int i = 0; i < size; i++) {{
        if (scanf("%d", &number) != 1) return 1;
        total += number;
    }}
    printf("%lld\\n", total + (test == {wrong}));
}}
'''
    if language == 'py':
        special = f'if test == {case}:\n    ' + ({'RTE':'raise SystemExit(1)','TLE':'while True: pass'}[verdict]) if verdict in ('RTE','TLE') else ''
        return f'''import sys
test, size, *numbers = map(int, sys.stdin.buffer.read().split())
{special}
print(sum(numbers) + (test == {wrong}))
'''
    if language == 'kt':
        special = f'if (test == {case}) ' + ({'RTE':'kotlin.system.exitProcess(1)','TLE':'while (true) {}'}[verdict]) if verdict in ('RTE','TLE') else ''
        return f'''fun main() {{
    val input = java.io.BufferedReader(java.io.InputStreamReader(System.`in`))
    val test = input.readLine().substringBefore(' ').toInt()
    {special}
    val total = input.readLine().split(' ').sumOf {{ it.toLong() }}
    println(total + if (test == {wrong}) 1 else 0)
}}
'''
    special = f'if (test == {case}) ' + ({'RTE':'System.exit(1);','TLE':'for (;;) {}'}[verdict]) if verdict in ('RTE','TLE') else ''
    return f'''import java.io.*;
public class Main {{
    public static void main(String[] args) throws IOException {{
        BufferedReader reader = new BufferedReader(new InputStreamReader(System.in));
        int test = Integer.parseInt(reader.readLine().split(" ")[0]);
        {special}
        long sum = 0;
        for (String token : reader.readLine().split(" ")) sum += Integer.parseInt(token);
        System.out.println(sum + (test == {wrong} ? 1 : 0));
    }}
}}
'''


def schedule(profile, seed):
    if profile in ('shuffled', 'burst', 'simultaneous'):
        rows = list(plan(seed, profile))
        beginning = min(row['first_second'] for row in rows)
        for row in rows:
            # Compare identical arrivals in both modes. Keep the existing model's think
            # times and use a fixed verdict allowance for each retry.
            at = row['first_second'] - beginning
            for attempt in row['attempts']:
                yield (at, row['team'], row['problem'], row['language'], attempt['verdict'],
                       attempt['tests'], (row['cpp_draw'] or 1) < .5)
                at += (attempt['retry_after_s'] or 0) + 30
    elif profile in ('closing', 'gh'):
        rng = random.Random(seed)
        history = Path('backups/domjudge-history/contests/2025/acpc/replay.jsonl')
        with history.open() as stream:
            rows = [json.loads(line) for line in stream if line.strip()]
        teams = {name: index+1 for index,name in enumerate(sorted({r['team'] for r in rows if r['in_window']}))}
        verdicts = {'correct':'AC', 'wrong-answer':'WA', 'timelimit':'TLE',
                    'run-error':'RTE', 'compiler-error':'CE', 'no-output':'WA'}
        start, end = (17700,18000) if profile == 'closing' else (14880,16680)
        for row in rows:
            if not row['in_window'] or not start <= row['offset_s'] < end:
                continue
            problem = row['problem']
            if profile == 'gh' and problem not in ('G', 'H'):
                continue
            if problem not in CASES:
                problem = 'B'
            verdict = verdicts[row['first_result']]
            language = {'cpp':'cpp','py3':'py','c':'c','java':'java','kt':'kt'}[row['language']]
            cases = min(CASES[problem], max(1, row['runs']))
            yield (row['offset_s']-start, teams[row['team']], problem, language, verdict, cases, rng.random() < .5)


class LoginToken(HTMLParser):
    token = None

    def handle_starttag(self, tag, attrs):
        element = dict(attrs)
        if tag == 'input' and element.get('name') == '_csrf_token':
            self.token = element['value']


def login_team(ca, url, user, password, contest):
    client = session(ca)
    page = call(client, 'GET', url+'login')
    parser = LoginToken()
    parser.feed(page.text)
    if parser.token is None:
        raise RuntimeError('No browser login token')
    call(client, 'POST', url+'login', (302,303),
         data={'_username':user,'_password':password,'_csrf_token':parser.token})
    call(client, 'GET', url+f'team/change-contest/{contest}', (302,303))
    page = call(client, 'GET', url+'team')
    if not re.search(r'enableRefresh\(\s*[\'"][^\'"]*/team[\'"]\s*,\s*10\s*,', page.text):
        raise RuntimeError('Team page does not advertise its ten-second refresh')
    return client


def create(client, api, label, roster):
    contests = call(client, 'GET', api+'contests').json()
    if any(row['id'] == label for row in contests):
        raise RuntimeError('Choose an unused rehearsal contest ID')
    if any(row['id'] != 'demo' and not row['id'].startswith('acpc-rehearsal-') for row in contests):
        raise RuntimeError('An unexpected contest exists')
    for section in ('teams', 'accounts'):
        path = roster / f'domjudge-{section}.json'
        call(client, 'POST', api+'users/'+section, files={'json':(path.name,path.read_bytes(),'application/json')})
    # Keep the rehearsal active during the requested test window.
    now = datetime.now(timezone.utc)
    payload = {'id': label, 'name': label, 'start_time': (now-timedelta(seconds=10)).isoformat(timespec='seconds'),
               'duration':'05:00:00', 'deactivate_time':(now+timedelta(hours=5)).isoformat(timespec='seconds'),
               'scoreboard_freeze_duration':'01:00:00'}
    call(client,'POST',api+'contests',files={'json':('contest.json',json.dumps(payload),'application/json')})
    for problem in CASES:
        call(client,'POST',api+f'contests/{label}/problems',
             files={'zip':(f'{label}-{problem.lower()}.zip',package(label,problem),'application/zip')})
    emit(created=label)


def run(client, api, ca, label, accounts, profile, seed, scale, mode, worker_count):
    route = api+f'contests/{label}/'
    if call(client, 'GET', route + 'submissions').json():
        raise RuntimeError('Use a rehearsal contest without prior submissions')
    rows = call(client, 'GET', route + 'teams').json()
    seen = {team['id'] for team in rows if not team.get('hidden')}
    if not set(accounts) <= seen:
        raise RuntimeError('All 70 rehearsal teams must be visible')
    scoreboard = call(client,'GET',route+'scoreboard').json()
    if not set(accounts) <= {row['team_id'] for row in scoreboard['rows']}:
        raise RuntimeError('All 70 rehearsal teams must appear on the scoreboard')
    problems = call(client,'GET',route+'problems').json()
    if {p['id']:p['test_data_count'] for p in problems} != {f'{label}-{p.lower()}':n for p,n in CASES.items()}:
        raise RuntimeError('Unexpected problem set or testcase count')
    workers = call(client,'GET',api+'judgehosts').json()
    active = {w['hostname'] for w in workers if w['enabled'] and time.time()-float(w.get('polltime') or 0) < 60}
    if len(active) != worker_count:
        raise RuntimeError(f'Expected {worker_count} active workers, got {len(active)}')
    settings = call(client,'GET',api+'config').json()
    if bool(settings['enable_parallel_judging']) != (mode == 'parallel'):
        raise RuntimeError('The actual parallel judging setting does not match the test mode')

    queue = list(schedule(profile, seed))
    heapq.heapify(queue)
    sent, done, visible_at, reads = {}, {}, {}, []
    browser = api.removesuffix('api/v4/')
    contest = call(client, 'GET', route.rstrip('/')).json()['cid']
    users = sorted(accounts)
    with ThreadPoolExecutor(max_workers=8) as logins:
        team_sessions = list(logins.map(lambda user: login_team(ca, browser, user, accounts[user], contest), users))
    emit(authenticated_team_pages=len(team_sessions), refresh_seconds=10)
    public = session(ca)
    call(public, 'GET', browser+f'public/change-contest/{contest}', (302,303))
    start = time.monotonic() + 1
    next_read, next_team, next_poll = start, start, start + 2
    waiting = set()
    posts = set()
    deadline = start + max(job[0] for job in queue)*scale + 360

    def send(job):
        _, number, problem, language, verdict, case, pch = job
        user = f'acpcperf{number:02d}'
        if not hasattr(LOCAL, 'client'):
            LOCAL.client = session(ca)
        at = time.time()
        tick = time.monotonic()
        result = call(LOCAL.client, 'POST', route+'submissions', (200, 201),
                      auth=(user,accounts[user]), data={'problem':f'{label}-{problem.lower()}','language':LANG[language]},
                      files={'code[]':(FILES[language],program(language,verdict,case,pch),'text/plain')})
        return result.json()['id'].removeprefix('s'), dict(team=user, problem=problem, language=LANG[language], expected=verdict,
                                        sent_utc=at, post_ms=1000*(time.monotonic()-tick))

    def read(which):
        if not hasattr(LOCAL,'public'):
            LOCAL.public = session(ca)
        tick = time.monotonic()
        endpoint = ['scoreboard','state','problems','clarifications','public'][which%5]
        if endpoint == 'public':
            call(public, 'GET', browser+'public')
        else:
            call(LOCAL.public,'GET',route+endpoint)
        return endpoint, 1000*(time.monotonic()-tick), {}

    def read_team(which):
        tick = time.monotonic()
        page = call(team_sessions[which % 70], 'GET', browser + 'team',
                    headers={'X-Requested-With': 'XMLHttpRequest'})
        now = time.time()
        # The team template links to verdict details only once a visible result exists.
        links = re.findall(r'href="[^"]*/team/submission/(\d+)"', page.text)
        return 'team', 1000 * (time.monotonic() - tick), dict.fromkeys(links, now)

    def record_read(result):
        endpoint, elapsed, visible = result
        reads.append((endpoint, elapsed))
        for sid, observed in visible.items():
            visible_at[sid] = min(observed, visible_at.get(sid, observed))

    emit(started=label, profile=profile, seed=seed, scale=scale, mode=mode, planned=len(queue), visible=len(accounts), workers=worker_count)
    with ThreadPoolExecutor(max_workers=70 if profile == 'simultaneous' else 24) as writers, ThreadPoolExecutor(max_workers=40) as readers:
        sequence = 0
        team_sequence = 0
        last_judgement = None
        while True:
            now = time.monotonic()
            if not queue and not posts and len(done) == len(sent):
                if sent.keys() <= visible_at.keys():
                    break
                if last_judgement is None:
                    last_judgement = now
                elif now - last_judgement > 20:
                    raise RuntimeError('Some observed verdicts never reached the team pages')
            if now > deadline:
                raise RuntimeError(f'Timeout: {len(sent)} submissions, {len(done)} terminal verdicts')
            while queue and now >= start+queue[0][0]*scale and len(posts) < 70:
                posts.add(writers.submit(send,heapq.heappop(queue)))
            for future in tuple(posts):
                if future.done():
                    sid, row = future.result()
                    if sid in sent:
                        raise RuntimeError('Duplicate submission ID')
                    sent[sid] = row
                    emit(submission=sid, **row)
                    posts.remove(future)
            for future in tuple(waiting):
                if future.done():
                    record_read(future.result())
                    waiting.remove(future)
            if now >= next_read:
                if len(waiting) >= 64:
                    raise RuntimeError('Read backlog reached the safety limit')
                waiting.add(readers.submit(read,sequence))
                next_read = max(now, next_read) + .125
                sequence += 1
            if now >= next_team:
                if len(waiting) >= 64:
                    raise RuntimeError('Team page backlog reached the safety limit')
                waiting.add(readers.submit(read_team,team_sequence))
                next_team = max(now, next_team) + 10/70
                team_sequence += 1
            if now >= next_poll and sent:
                for row in call(client,'GET',route+'judgements').json():
                    sid = row['submission_id'].removeprefix('s')
                    if sid not in sent or sid in done or not row.get('valid') or not row.get('judgement_type_id'):
                        continue
                    expect = sent[sid]['expected']
                    actual = row['judgement_type_id']
                    if actual != expect:
                        raise RuntimeError(f'Submission {sid} verdict was {actual}, expected {expect}')
                    data = {field:datetime.fromisoformat(row[field]).timestamp()-sent[sid]['sent_utc']
                            for field in ('start_time','end_time')}
                    done[sid] = data
                    emit(judgement=sid, actual=actual, **data)
                next_poll = now + 2
            time.sleep(.025)
        for future in waiting:
            record_read(future.result())
    for team_session in team_sessions:
        team_session.close()
    public.close()
    waits = [row['start_time'] for row in done.values()]
    verdicts = [row['end_time'] for row in done.values()]
    posts_ms = [row['post_ms'] for row in sent.values()]
    visible_verdicts = [visible_at[sid] - record['sent_utc'] for sid, record in sent.items()]
    emit(finished=label, count=len(sent), reads=len(reads), queue_p95_s=percentile(waits,95), queue_max_s=max(waits),
         verdict_p95_s=percentile(verdicts,95), verdict_max_s=max(verdicts),
         visible_verdict_p95_s=percentile(visible_verdicts,95), post_p95_ms=percentile(posts_ms,95),
         post_p99_ms=percentile(posts_ms,99), read_p95_ms=percentile([elapsed for _, elapsed in reads],95),
         team_page_p95_ms=percentile([elapsed for endpoint,elapsed in reads if endpoint=='team'],95),
         scoreboard_p95_ms=percentile([elapsed for endpoint,elapsed in reads if endpoint in ('scoreboard','public')],95))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=['create','run'])
    parser.add_argument('label')
    parser.add_argument('--roster', type=Path, required=True)
    parser.add_argument('--vault-file', type=Path, required=True)
    parser.add_argument('--profile', choices=['shuffled','burst','simultaneous','closing','gh'], default='simultaneous')
    parser.add_argument('--seed', type=int, default=2026)
    parser.add_argument('--scale', type=float, default=1)
    parser.add_argument('--mode', choices=['parallel','sequential'], default='parallel')
    parser.add_argument('--workers', choices=(6, 9), type=int, default=9,
                        help='Expected fresh workers. Use six only during a deliberate loss-of-host drill.')
    args = parser.parse_args()
    if not re.fullmatch(r'acpc-rehearsal-[a-z0-9-]{1,14}',args.label) or not .1 <= args.scale <= 1:
        parser.error('Use a unique acpc-rehearsal-* test label and a time scale between 0.1 and 1.')
    accounts = {row['username']:row['password'] for row in json.loads((args.roster/'domjudge-accounts.json').read_text())}
    if set(accounts) != {f'acpcperf{i:02d}' for i in range(1,71)}:
        parser.error('Expected exactly the 70 rehearsal accounts')
    api, ca, _ = target()
    password = subprocess.check_output(['ansible-vault','view','--vault-id',f'acpc-pki@{args.vault_file}',
                                         str(Path(ca).with_name('domjudge-admin.vault'))],text=True).strip()
    with session(ca, ('admin',password)) as client:
        if call(client,'GET',api+'info').json()['domjudge']['version'] != '9.0.3':
            raise RuntimeError('Deploy the verified release before running this rehearsal')
        if args.action == 'create':
            create(client,api,args.label,args.roster)
        else:
            run(client,api,ca,args.label,accounts,args.profile,args.seed,args.scale,args.mode,args.workers)


if __name__ == '__main__':
    main()
