"""Offline compiler checks. Uses a scratch include tree and never changes the image."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time

INCLUDE = '#include <bits/stdc++.h>\n'
BODY = """
int main() {
    std::vector<int> v{3, 10, 7};
    std::ranges::sort(v);
    std::cout << std::accumulate(v.begin(), v.end(), 0) << '\\n';
}
"""
CASES = {
    'first': INCLUDE + BODY,
    'alias-before': 'using i64 = long long;\n' + INCLUDE + BODY,
    'other-header-first': '#include <vector>\n' + INCLUDE + BODY,
    'unrelated-macro': '#define ACPC_LOCAL 1\n' + INCLUDE + BODY,
    'debug-containers': '#define _GLIBCXX_DEBUG\n' + INCLUDE + BODY,
    'assert-disabled': '#define NDEBUG\n' + INCLUDE + BODY.replace('std::cout', 'assert(false); std::cout'),
    'optimize': '#pragma GCC optimize("O3")\n' + INCLUDE + BODY,
    'target': '#pragma GCC target("popcnt")\n' + INCLUDE + BODY,
    'pbds': INCLUDE + '#include <ext/pb_ds/assoc_container.hpp>\n' + BODY.replace(
        'std::cout', '__gnu_pbds::gp_hash_table<int,int> t; t[0] = 20; std::cout'),
    'int-after': INCLUDE + '#define int long long\n' + BODY.replace('int main()', 'signed main()'),
    'no-bits': '#include <algorithm>\n#include <vector>\n#include <iostream>\n#include <numeric>\n' + BODY,
    'compile-error': INCLUDE + 'int main(){ no_such_function(); }\n',
}


def benchmark(flags, directory, version, standard, pairs):
    """Alternate build order after one warm-up pair. Keep execution outside the timer."""
    code = subprocess.check_output([
        'git', '-C', '../domjudge-2026', 'show',
        '9.0.2-acpc.2:example_problems/boolfind/submissions/accepted/boolfind-test-correct.cc'])
    if hashlib.sha256(code).hexdigest() != '61266580c5b6bfccdb971e77f681a619b7ae29e2b4e1a62d192bc2400f88ea8c':
        raise RuntimeError('Unexpected boolfind source')
    src, exe = directory / 'probe.cpp', directory / 'probe'
    src.write_bytes(INCLUDE.encode() + code)
    for pair in range(pairs + 1):
        order = ['plain', 'pch'] if pair % 2 else ['pch', 'plain']
        for tree in order:
            cmd = flags + ['-isystem', directory / tree, '-x', 'c++', src, '-o', exe]
            if not pair:
                # Check the trace only during warm-up to avoid timing stderr output.
                trace = subprocess.run(cmd + ['-H'], capture_output=True, text=True, check=True)
                hit = bool(re.search(r'^! .*/bits/stdc\+\+\.h\.gch', trace.stderr, re.M))
                if hit != (tree == 'pch'):
                    raise RuntimeError(f'{version} {tree}: unexpected trace')
            else:
                start = time.monotonic()
                subprocess.run(cmd, check=True)
                elapsed = time.monotonic() - start
            result = subprocess.check_output([exe], input=b'1\n4\ntrue\nfalse\n', timeout=5)
            if result != b'READ 2\nREAD 3\nOUTPUT 2\n':
                raise RuntimeError(f'{version} {tree}: unexpected transcript')
            if pair:
                print(json.dumps(dict(version=version, standard=standard, pair=pair, tree=tree,
                                      seconds=round(elapsed, 6))), flush=True)


def run(root, major, standard, pairs):
    compiler = root / 'usr/bin' / f'g++-{major}'
    version = subprocess.check_output([compiler, '--version'], text=True).splitlines()[0]
    bits = Path('bits/stdc++.h')
    header = root / 'usr/include/x86_64-linux-gnu/c++' / str(major) / bits
    flags = [compiler, '--sysroot=' + str(root), '-g', '-O2', '-std=' + standard, '-static']
    with tempfile.TemporaryDirectory() as work:
        directory = Path(work)
        for tree in ['plain', 'pch']:
            include = directory / tree
            (include / 'bits').mkdir(parents=True)
            shutil.copyfile(header, include / bits)
        subprocess.run(flags + ['-x', 'c++-header', directory / 'pch' / bits,
                                '-o', directory / 'pch/bits/stdc++.h.gch'], check=True)
        if pairs:
            return benchmark(flags, directory, version, standard, pairs)
        for name, code in CASES.items():
            src = directory / 'probe.cpp'
            src.write_text(code)
            exe = directory / 'probe'
            hits, outcomes = [], []
            for tree in ['plain', 'pch']:
                result = subprocess.run(flags + ['-isystem', directory / tree, '-x', 'c++',
                                                 '-H', '-Winvalid-pch', src, '-o', exe],
                                        capture_output=True, text=True)
                hits.append(bool(re.search(r'^! .*/bits/stdc\+\+\.h\.gch', result.stderr, re.M)))
                if name == 'compile-error':
                    if result.returncode == 0 or 'no_such_function' not in result.stderr:
                        raise RuntimeError(f'{version} {name} {tree}: expected compile error')
                elif result.returncode:
                    if name != 'target' or 'target specific option mismatch' not in result.stderr:
                        errors = [s for s in result.stderr.splitlines() if 'error:' in s]
                        raise RuntimeError(f'{version} {name} {tree}: {errors[:3]}')
                elif subprocess.check_output([exe], timeout=5) != b'20\n':
                    raise RuntimeError(f'{version} {name} {tree}: wrong output')
                outcomes.append('CE' if result.returncode else '20')
            if outcomes[0] != outcomes[1]:
                raise RuntimeError(f'{version} {name}: changed outcome {outcomes}')
            if hits[0] or (name == 'first' and not hits[1]) or (name == 'no-bits' and hits[1]):
                raise RuntimeError(f'{version} {name}: unexpected header trace {hits}')
            print(json.dumps(dict(version=version, standard=standard, case=name, hit=hits[1],
                                  outcome=outcomes[0])), flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=Path('../icpc-image/base/wf2026/root'))
    parser.add_argument('--benchmark', action='store_true', help='Time six pairs of boolfind builds instead')
    args = parser.parse_args()
    for major, standard in [(13, 'gnu++20'), (14, 'gnu++23')]:
        run(args.root.resolve(), major, standard, 6 if args.benchmark else 0)
