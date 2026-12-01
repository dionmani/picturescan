#!/bin/sh
# Start as root only long enough to make /data writable (Unraid creates missing
# host folders as root), then run the app as PUID:PGID (Unraid default nobody:users).
set -e
PUID="${PUID:-99}"
PGID="${PGID:-100}"
umask "${UMASK:-022}"
if [ "$(id -u)" = "0" ]; then
    mkdir -p /data/cache /data/thumbs
    chown "$PUID:$PGID" /data /data/cache /data/thumbs
    exec setpriv --reuid="$PUID" --regid="$PGID" --clear-groups "$@"
fi
exec "$@"
