#!/usr/bin/env bash
set -eu

if [[ ${1:-} == --check ]]; then
    shift
    exec "$(dirname -- "$0")/check.sh" "$@"
fi
exec python3 -B "$(dirname -- "$0")/manage.py" install "$@"
