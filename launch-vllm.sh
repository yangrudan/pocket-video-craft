#!/bin/sh
set -eu
STUDIO_ROOT=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
if [ -f "$STUDIO_ROOT/config.local.sh" ]; then
    . "$STUDIO_ROOT/config.local.sh"
fi
STUDIO_DATA_DIR=${STUDIO_DATA_DIR:-${XDG_DATA_HOME:-$HOME/.local/share}/oiioii-local/data-20261014-comic}
export STUDIO_DATA_DIR
mkdir -p "$STUDIO_DATA_DIR/logs"
printf 'Studio log: %s/logs/server.log\n' "$STUDIO_DATA_DIR"
exec python3 "$STUDIO_ROOT/server.py" --port "${STUDIO_PORT:-4188}" "$@" >>"$STUDIO_DATA_DIR/logs/server.log" 2>&1
