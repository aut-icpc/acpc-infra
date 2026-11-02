#!/usr/bin/env python3
"""Store a temporary sudo password without passing it through chat or shell history."""
import getpass
import os
from pathlib import Path

path = Path('/tmp/acm-ansible-become-pass')
password = getpass.getpass('ACM sudo password (temporary local file): ')
if not password:
    raise SystemExit('Empty password; nothing saved.')
fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'w') as stream:
    stream.write(password + '\n')
print(f'Saved {path} with mode 0600. It will be deleted after the run.')
