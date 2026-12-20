"""Read the packaged compile bundles using DOMjudge's bundle hash format."""

import hashlib
import json
from pathlib import Path
import sys
import zipfile

names = json.loads(sys.argv[1])
source = Path('/opt/domjudge/domserver/sql/files/defaultdata')
hashes = {}
for name in names:
    with zipfile.ZipFile(source / f'{name}.zip') as bundle:
        parts = []
        for entry in sorted(bundle.infolist(), key=lambda item: item.filename):
            # The API upload accepts executable files, without archive metadata files.
            if entry.is_dir() or Path(entry.filename).name != entry.filename or entry.filename == 'domjudge-executable.ini':
                raise SystemExit(f'Unexpected entry in {name}.zip: {entry.filename}')
            data = bundle.read(entry)
            if not data or entry.create_system != 3:
                raise SystemExit(f'Missing file data or Unix attributes in {name}.zip: {entry.filename}')
            executable = '1' if entry.external_attr & (0o100 << 16) else ''
            parts.append(hashlib.md5(data).hexdigest() + entry.filename + executable)
        hashes[name] = hashlib.md5(''.join(parts).encode()).hexdigest()
print(json.dumps(hashes))
