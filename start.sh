#!/bin/sh
set -eu

repo_root=$(CDPATH='' cd "$(dirname "$0")" && pwd)
mode=production
case "$#:${1-}" in
    0:) ;;
    1:--dev) mode=development ;;
    *) echo "Usage: sh $0 [--dev]" >&2; exit 2 ;;
esac

set -- uv run uvicorn app.main:app --host 127.0.0.1 --port 8000 --no-proxy-headers
if [ "$mode" = development ]; then
    set -- "$@" --reload
fi

(
    cd "$repo_root/backend"
    export APP_ENV="$mode"
    exec "$@"
) &
backend_pid=$!
trap 'kill "$backend_pid" 2>/dev/null || true; wait "$backend_pid" 2>/dev/null || true' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

cd "$repo_root/frontend"
echo 'Open http://127.0.0.1:5173.'
npm run dev -- --host 127.0.0.1
