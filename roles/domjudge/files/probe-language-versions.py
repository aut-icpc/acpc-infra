"""Read version output inside a running judgehost's submission chroot."""

import json
import os
import shlex
import subprocess
import sys


chroot = '/chroot/domjudge'
commands_by_language = json.loads(sys.argv[1])

# The JVM uses /proc. The caller runs this in a private mount namespace so
# the bind mount ends with the probe and never changes the running judgehost.
subprocess.run(['mount', '--bind', '/proc', f'{chroot}/proc'], check=True)
versions = []
for language, commands in commands_by_language.items():
    report = {'id': language}
    for component, argv in commands.items():
        output = subprocess.run(
            ['/usr/sbin/chroot', chroot, *argv],
            env={**os.environ, 'PATH': '/usr/local/bin:/usr/bin:/bin', 'LC_ALL': 'C'},
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=30,
        )
        if output.returncode or not output.stdout.strip():
            raise SystemExit(f'{language} {component} probe failed: {output.stdout.strip()}')
        report[component] = {'version_command': shlex.join(argv), 'version': output.stdout.strip()}
    versions.append(report)
print(json.dumps(versions))
