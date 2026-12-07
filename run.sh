#!/bin/sh
set -eu
CDPATH= cd -P "$(dirname "$0")"

python=.venv/bin/python
if [ ! -x "$python" ]; then
    python3 -m venv .venv
fi

"$python" -c 'import sys; sys.version_info >= (3, 10) or sys.exit("Cutform requires Python 3.10 or later.")'

if ! "$python" -c 'import svg2fcm.svg.loader, shapely, cssselect2' 2>/dev/null; then
    "$python" -m pip install -r requirements.txt
fi

echo 'Starting Cutform at http://127.0.0.1:8787/ (Ctrl+C to stop)'
exec "$python" server.py
