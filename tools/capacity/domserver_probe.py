"""Measure the test DOMserver's public demo API using verified HTTPS and SSH."""
import argparse
import concurrent.futures
import json
import math
import os
from pathlib import Path
import shlex
import subprocess
import threading
import time
from datetime import datetime, timezone

import requests
import yaml

# Runs unprivileged over a single SSH connection. Only reads kernel counters.
SAMPLER = r"""
import json, os, sys, time
from pathlib import Path
groups = {}
for proc in Path('/proc').glob('[0-9]*'):
    try:
        name = (proc/'comm').read_text().strip()
        if name not in ('nginx', 'php-fpm', 'mariadbd'):
            continue
        path = (proc/'cgroup').read_text().strip().split('::/')[-1]
        if '/docker-' in path:
            groups.setdefault(name, set()).add(Path('/sys/fs/cgroup')/path)
    except FileNotFoundError:
        pass
(app,) = groups['php-fpm']
(db,) = groups['mariadbd']
(tls,) = groups['nginx'] - {app}
for _ in sys.stdin:
    cpu = list(map(int, Path('/proc/stat').read_text().splitlines()[0].split()[1:9]))
    mem = int(Path('/proc/meminfo').read_text().split('MemAvailable:')[1].split()[0])
    disk = list(map(int, Path('/sys/block/sda/stat').read_text().split()))
    out = dict(utc=time.time(), t=time.monotonic(), available_kib=mem,
               busy=sum(cpu[i] for i in [0,1,2,5,6])/os.sysconf('SC_CLK_TCK'),
               iowait=cpu[4]/os.sysconf('SC_CLK_TCK'), writes=disk[4], write_ms=disk[7],
               vcpus=os.cpu_count())
    for name, folder in [('app',app),('db',db),('tls',tls)]:
        out[name] = int((folder/'cpu.stat').read_text().split()[1])/1e6
    print(json.dumps(out), flush=True)
"""

MIX = ('submissions', 'problems', 'state', 'clarifications')
LOCAL = threading.local()


def target():
    inventory = yaml.safe_load(Path('inventory/hosts.yml').read_text())
    group = inventory['all']['children']['acm']
    host = group['hosts']['vm.acm1']['ansible_host']
    if yaml.safe_load(Path('inventory/group_vars/all.yml').read_text())['deployment_stage'] != 'test':
        raise RuntimeError('Test deployment only')
    ca = Path(os.environ.get('ACPC_PKI_DIR', '../acpc-pki')) / 'ca.crt'
    ssh = ['ssh', '-F', '/dev/null', '-i', os.path.expanduser('~/.ssh/acm_ansible'),
           '-o', 'UserKnownHostsFile=' + os.path.expanduser('~/.ssh/known_hosts'),
           '-o', 'IdentitiesOnly=yes', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=6',
           '-o', 'StrictHostKeyChecking=yes', '-p', str(group['vars']['ssh_port']),
           group['vars']['ansible_user'] + '@' + host, 'python3 -u -c ' + shlex.quote(SAMPLER)]
    return 'https://' + host + '/api/v4/', str(ca), ssh


def session(ca):
    if not hasattr(LOCAL, 'client'):
        LOCAL.client = requests.Session()
        LOCAL.client.trust_env = False
        LOCAL.client.verify = ca
    return LOCAL.client


def get(base, ca, path):
    response = session(ca).get(base + path, timeout=3, allow_redirects=False)
    if response.status_code != 200:
        raise RuntimeError(f'{path} returned {response.status_code}')
    return response.json()


def snapshot(process):
    process.stdin.write('sample\n')
    process.stdin.flush()
    line = process.stdout.readline()
    if not line:
        raise RuntimeError('SSH sampler exited')
    return json.loads(line)


def percentile(values, p):
    return round(sorted(values)[math.ceil(len(values)*p/100)-1], 3)


def phase(process, workers, base, ca, rate, seconds):
    def one(i):
        start = time.monotonic()
        get(base, ca, 'contests/demo/' + MIX[i % len(MIX)])
        return (time.monotonic() - start) * 1000

    samples = [snapshot(process)]
    start = time.monotonic()
    futures = []
    pending = set()
    # At most eight in flight. Drop missed slots instead of creating a catch-up burst.
    skipped = 0
    for i in range(seconds * max(rate, 1)):
        due = start + i / max(rate, 1)
        time.sleep(max(0, due - time.monotonic()))
        if i and i % (5 * max(rate, 1)) == 0:
            samples.append(snapshot(process))
            a, b = samples[-2:]
            if (b['busy'] - a['busy']) / (b['t'] - a['t']) > .8 * b['vcpus']:
                raise RuntimeError('CPU guard reached')
        if not rate:
            continue
        for future in list(pending):
            if future.done():
                future.result()
                pending.remove(future)
        if time.monotonic() - due > 1/rate or len(pending) >= 8:
            skipped += 1
            continue
        futures.append(workers.submit(one, i))
        pending.add(futures[-1])
    time.sleep(max(0, start + seconds - time.monotonic()))
    times = [f.result() for f in futures]
    samples.append(snapshot(process))
    first, last = samples[0], samples[-1]
    elapsed = last['t'] - first['t']
    result = dict(rate=rate, count=len(times), skipped=skipped, seconds=elapsed,
                  samples=samples, rps=len(times)/elapsed)
    for name in ('app', 'db', 'tls', 'busy', 'iowait'):
        result[name] = (last[name]-first[name])/elapsed
    if times:
        result['latency_ms'] = {str(p): percentile(times, p) for p in (50, 95, 99, 100)}
    print(json.dumps(result), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--run', action='store_true', required=True, help='Run the bounded read test')
    parser.parse_args()
    base, ca, ssh = target()
    contests = get(base, ca, 'contests')
    if len(contests) != 1 or contests[0]['id'] != 'demo' or (
            datetime.fromisoformat(contests[0]['end_time']) >= datetime.now(timezone.utc)):
        raise RuntimeError('Expected only the ended demo contest')
    sizes = {p: len(get(base, ca, 'contests/demo/' + p)) for p in MIX}
    print(json.dumps(dict(demo=sizes, version=get(base, ca, 'info')['domjudge']['version'])), flush=True)
    with subprocess.Popen(ssh, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True) as proc:
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            for rate in (0, 10, 50, 0, 50, 10, 0):
                phase(proc, pool, base, ca, rate, 30)
        proc.stdin.close()
        if proc.wait(timeout=10):
            raise RuntimeError('SSH sampler failed')


if __name__ == '__main__':
    main()
