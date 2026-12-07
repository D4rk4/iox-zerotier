#!/bin/sh
set -eu
cd "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"
app=${APP_NAME:-ZeroTier}
package=${1:-dist/zerotier.tar}
payload=${ACTIVATION_FILE:-activate.json}
[ -s "$package" ] || { echo 'Package not found; run ./mkIOx.sh first.' >&2; exit 1; }
[ -s "$payload" ] || { echo 'Prepare a local activate.json first.' >&2; exit 1; }
command -v ioxclient >/dev/null || { echo 'Missing ioxclient.' >&2; exit 1; }
printf 'Upgrading app %s using the active ioxclient profile. Back up persistent data first.\n' "$app"
ioxclient application stop "$app"
ioxclient application deactivate "$app"
ioxclient application upgrade "$app" "$package"
ioxclient application activate --payload "$payload" "$app"
ioxclient application start "$app"
