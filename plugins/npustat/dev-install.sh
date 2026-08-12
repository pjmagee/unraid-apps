#!/bin/bash
# dev-install — build the payload from THIS checkout and apply it live.
# Run ON the Unraid box, from plugins/npustat/:
#
#   ./dev-install.sh
#
# For hacking on the tile. Normal installation is Plugins -> Install Plugin with
# https://github.com/pjmagee/unraid-apps/releases/latest/download/npustat.plg
#
# It applies the payload with the exact command the boot path uses, so a dev
# install is also a rehearsal of the next boot. It does NOT register the plugin
# with Unraid's plugin manager — install the .plg properly for that, or the tile
# disappears on reboot.
set -euo pipefail

NAME=npustat
HERE=$(cd "$(dirname "$0")" && pwd)
FLASHDIR=/boot/config/plugins/$NAME
VERSION=$(sed -n 's/.*<!ENTITY version *"\([^"]*\)".*/\1/p' "$HERE/$NAME.plg" | head -1)

[ -d "$HERE/src/usr" ] || { echo "no src/usr next to this script"; exit 1; }
[ -d /usr/local/emhttp ] || { echo "this is not an Unraid box (/usr/local/emhttp missing)"; exit 1; }

echo "==> building $NAME-$VERSION.tgz"
mkdir -p "$FLASHDIR"
tar --sort=name --mtime='UTC 2020-01-01' --owner=0 --group=0 --numeric-owner --format=gnu \
    -C "$HERE/src" -cf - usr | gzip -n > "$FLASHDIR/$NAME-$VERSION.tgz"
echo "    md5 $(md5sum "$FLASHDIR/$NAME-$VERSION.tgz" | cut -d' ' -f1)"

echo "==> applying live (same tar the boot path runs)"
tar -xzf "$FLASHDIR/$NAME-$VERSION.tgz" -C /

echo "==> smoke test (twice, so the second poll has a utilization delta)"
php "/usr/local/emhttp/plugins/$NAME/npustatus.php"; echo
sleep 2
php "/usr/local/emhttp/plugins/$NAME/npustatus.php"; echo

echo
echo "Refresh the Unraid dashboard. No restart needed: emhttp reads .page files"
echo "per dashboard load and the status endpoint is a plain PHP file."
