#!/usr/bin/env bash
set -euo pipefail
printf 'Hello from %s\n' "$(hostname)"
for argument in "$@"; do
    printf 'Argument: <%s>\n' "$argument"
done
