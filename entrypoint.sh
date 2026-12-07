#!/bin/sh
set -eu
umask 077

log() { printf '%s\n' "iox-zerotier: $*" >&2; }
die() { log "$*"; exit 1; }
valid_ifname() {
    case "$1" in ''|*[!a-zA-Z0-9_.-]*|-*) return 1 ;; esac
    [ "${#1}" -le 15 ]
}
positive_integer() {
    case "$1" in ''|*[!0-9]*|0*) return 1 ;; esac
}

# Keep the original IOx state location for existing installations.
data=${CAF_APP_PERSISTENT_DIR:-/data}
network=${ZT_NETWORK_ID:-${1:-}}
bridge_enabled=${ZT_BRIDGE:-1}
wan=${ZT_WAN_IFACE:-eth0}
lan=${ZT_LAN_IFACE:-eth1}
bridge=${ZT_BRIDGE_NAME:-br0}
mtu=${ZT_MTU:-1400}
timeout=${ZT_START_TIMEOUT:-180}
require_enable=${ZT_REQUIRE_ENABLE_FILE:-0}

[ "$#" -le 1 ] || die 'Supply exactly one network ID.'
case "$network" in ''|*[!0-9a-fA-F]*) die 'Set a 16-digit hexadecimal ZT_NETWORK_ID or pass it as the only argument.' ;; esac
[ "${#network}" -eq 16 ] || die 'Network ID must contain 16 hexadecimal digits.'
network=$(printf '%s' "$network" | tr '[:upper:]' '[:lower:]')
case "$data" in /*) ;; *) die 'Persistent directory must be an absolute path.' ;; esac
[ "$data" != / ] || die 'Persistent directory cannot be the filesystem root.'
case "$bridge_enabled:$require_enable" in [01]:[01]) ;; *) die 'Boolean options must be 0 or 1.' ;; esac
positive_integer "$timeout" || die 'ZT_START_TIMEOUT must be a positive integer.'
positive_integer "$mtu" || die 'ZT_MTU must be an integer.'
[ "$mtu" -ge 1280 ] && [ "$mtu" -le 9000 ] || die 'ZT_MTU must be between 1280 and 9000.'
for iface in "$wan" "$lan" "$bridge"; do
    valid_ifname "$iface" || die 'Invalid interface name.'
done
[ "$wan" != "$lan" ] && [ "$bridge" != "$wan" ] && [ "$bridge" != "$lan" ] || die 'WAN, LAN and bridge must be distinct.'
# Import credentials privately into persistent storage, never through image ENV.
[ -z "${ZEROTIER_API_SECRET:-}${ZEROTIER_IDENTITY_SECRET:-}${ZEROTIER_IDENTITY_PUBLIC:-}" ] || die 'Credential environment variables are no longer supported; use persistent files.'
for command in ip jq zerotier-one zerotier-cli; do
    command -v "$command" >/dev/null || die "Missing command: $command"
done
[ -c /dev/net/tun ] || die 'Expose /dev/net/tun and grant NET_ADMIN to the application.'
mkdir -p "$data"
chmod 0700 "$data"
for secret in identity.secret authtoken.secret; do
    if [ -f "$data/$secret" ]; then chmod 0600 "$data/$secret"; fi
done

pid=
bridge_created=0
# shellcheck disable=SC2329 # Invoked by the EXIT trap.
cleanup() {
    rc=$?
    trap - EXIT INT TERM
    if [ "$bridge_created" = 1 ]; then
        ip link set dev "$lan" nomaster 2>/dev/null || :
        ip link del dev "$bridge" 2>/dev/null || :
    fi
    if [ -n "$pid" ]; then
        kill -TERM "$pid" 2>/dev/null || :
        wait "$pid" 2>/dev/null || :
    fi
    exit "$rc"
}
trap cleanup EXIT
trap 'exit 0' INT TERM

if [ "$require_enable" = 1 ]; then
    log 'Waiting for ENABLE-ZT in persistent storage.'
    while [ ! -f "$data/ENABLE-ZT" ]; do sleep 1; done
fi

if [ "$bridge_enabled" = 1 ]; then
    ip link show dev "$wan" >/dev/null 2>&1 || die 'WAN interface is missing.'
    ip link show dev "$lan" >/dev/null 2>&1 || die 'LAN interface is missing.'
    if ip link show dev "$bridge" >/dev/null 2>&1; then die 'Bridge name is already in use.'; fi
    ip -j address show dev "$lan" | jq -e 'all(.[]; (.master == null) and all(.addr_info[]?; .scope == "link"))' >/dev/null || die 'LAN must be unnumbered and must not belong to another bridge.'
    mkdir -p "$data/networks.d"
    # Apply before join: the bridge port must never install managed L3 routes.
    printf '%s\n' 'allowManaged=0' 'allowGlobal=0' 'allowDefault=0' 'allowDNS=0' > "$data/networks.d/$network.local.conf"
fi

cli() { zerotier-cli "-D$data" "$@"; }
zerotier-one "$data" &
pid=$!
log 'Waiting for the local ZeroTier API.'
remaining=$timeout
until cli info >/dev/null 2>&1; do
    kill -0 "$pid" 2>/dev/null || die 'ZeroTier exited during startup.'
    [ "$remaining" -gt 0 ] || die 'Local API startup timed out.'
    remaining=$((remaining - 1))
    sleep 1
done
cli join "$network" >/dev/null || die 'Network join request failed.'

if [ "$bridge_enabled" = 1 ]; then
    for setting in allowManaged allowGlobal allowDefault allowDNS; do
        cli set "$network" "$setting=0" >/dev/null || die 'Could not disable managed L3 configuration.'
    done
    log 'Waiting for network authorization and its TAP interface.'
    remaining=$timeout
    zt_iface=
    while [ -z "$zt_iface" ]; do
        kill -0 "$pid" 2>/dev/null || die 'ZeroTier exited before network readiness.'
        zt_iface=$(cli -j listnetworks 2>/dev/null | jq -r --arg id "$network" '[.[] | select(.nwid == $id and .status == "OK") | .portDeviceName // empty] | if length == 1 then .[0] else empty end' 2>/dev/null) || zt_iface=
        [ -z "$zt_iface" ] || break
        [ "$remaining" -gt 0 ] || die 'Network readiness timed out; authorize the member in ZeroTier Central.'
        remaining=$((remaining - 1))
        sleep 1
    done
    valid_ifname "$zt_iface" || die 'Invalid TAP interface returned by ZeroTier.'
    [ "$zt_iface" != "$wan" ] && [ "$zt_iface" != "$lan" ] && [ "$zt_iface" != "$bridge" ] || die 'TAP interface conflicts with the configured interfaces.'
    ip link add name "$bridge" type bridge stp_state 1
    bridge_created=1
    for iface in "$lan" "$zt_iface"; do
        ip link set dev "$iface" mtu "$mtu"
        ip link set dev "$iface" master "$bridge"
        ip link set dev "$iface" up
    done
    ip link set dev "$bridge" mtu "$mtu" up
    log 'L2 bridge is up; validate end-to-end forwarding before cutover.'
fi

# Keep PID 1 responsible for child lifetime and signal forwarding.
while kill -0 "$pid" 2>/dev/null; do
    if [ "$bridge_enabled" = 1 ]; then
        ip link show dev "$zt_iface" >/dev/null 2>&1 || die 'TAP disappeared; restart the application to rebuild the bridge.'
    fi
    sleep 2
done
rc=0
wait "$pid" || rc=$?
pid=
[ "$rc" -ne 0 ] || rc=1
log 'ZeroTier exited; stopping the application.'
exit "$rc"
