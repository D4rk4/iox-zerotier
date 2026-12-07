# ZeroTier One on Cisco IOx

A container and packaging workflow for the **public upstream ZeroTier One**
client, with an optional Linux L2 bridge on Cisco IOx / IOS XE app-hosting.
The default build uses upstream **1.16.2**, pinned to its release commit. It is
built as a headless client (browser SSO and the controller are not included).
No private fork, custom root servers, identities or deployment configuration
are included. Use an authorized network in [ZeroTier Central](https://central.zerotier.com/);
“public upstream” does not mean making your virtual network publicly joinable.

This is a deployment template. Validate your exact router, IOS XE release and
IOx runtime before moving traffic. See [IOx deployment](docs/iox-deployment.md)
for the routed VPG example and acceptance checks.

## Topology

| Container interface | Purpose | Addressing |
| --- | --- | --- |
| `eth0` | Routed underlay to the Internet, through VPG0 | Configured by IOx |
| `eth1` | Local L2 port toward the router, through VPG1 | Unnumbered inside the container |
| Network-specific `zt…` TAP | Authorized ZeroTier network | Managed addresses/routes disabled in bridge mode |
| `br0` | Joins `eth1` and that exact TAP | Unnumbered; STP enabled |

The underlay stays outside the bridge. The router's overlay address belongs to
its routed VPG1. There is no requirement to move a physical WAN into an Ethernet
bridge-domain. Configure underlay routing/NAT/firewall policy for your own site.

## Build

Requirements: Docker with Buildx, Python 3.9+, and Cisco `ioxclient` on the build
host. Build for `linux/amd64` even if your workstation is ARM-based.

```sh
cp package.yaml.example package.yaml
./mkIOx.sh
```

The output is `dist/zerotier.tar`. Resource values in the descriptor are starting
values: check available CPU, RAM, persistent disk and image expansion space.
The build uses a clean staging directory, so local runtime files do not become
package artifacts. The Docker context also allows only `Dockerfile` and
`entrypoint.sh`.

Some IOx layer readers cannot consume the `blobs/sha256` layout emitted by newer
Docker image stores. The build normalizes a single Docker-save image into the
legacy `layer.tar` / `json` / `VERSION` layout, preserving layer order, image
configuration and tags, and checking each uncompressed layer digest. This
addresses the observed `Mandatory layer blobs is missing` packaging error.
Do not substitute `docker export`: it loses image-layer metadata.

To change the upstream release, update **both** `ZEROTIER_VERSION` and
`ZEROTIER_COMMIT` in the Dockerfile and validate the resulting image. Review
[upstream licensing](https://github.com/zerotier/ZeroTierOne/blob/1.16.2/LICENSE.txt)
before distributing a build.

## Configure and deploy

1. Review the [routed VPG template](docs/iox-deployment.md). Every address in the
   published examples is from documentation space and must be replaced locally.
2. Provide `NET_ADMIN` and `/dev/net/tun` to the application. Do not add
   `SYS_ADMIN` or `--privileged`. Some IOx releases reject explicit `NET_RAW`
   additions; inspect effective capabilities when testing rather than copying
   Docker flags blindly.
3. Set `ZT_NETWORK_ID` in the local app-hosting runtime configuration. It is not
   embedded in the distributed package. The entrypoint also accepts one network
   ID as its only argument.
4. Install, activate and start the application using the instructions in the
   deployment guide. In Central, authorize the member, enable **Allow Bridging**
   and disable automatic address assignment for this bridge member.
5. Confirm forwarding and persistence using the acceptance checks before cutover.

For an existing installation managed with `ioxclient`, copy
`activate.json.example` to ignored `activate.json`, edit its local network
bindings, and check the active `ioxclient` profile. The activation payload only
sets network bindings: configure capabilities and runtime variables separately.
Then, after backing up persistent data:

```sh
APP_NAME=ZeroTier ./redeploy.sh
```

This command interrupts the application. It stops on the first failure and never
uninstalls the app or deletes its persistent state. Ensure the activation path
on your IOS XE version retains the intended Docker options and environment.

## Runtime settings

| Variable | Default | Meaning |
| --- | --- | --- |
| `ZT_NETWORK_ID` | Required | Exactly one 16-digit hexadecimal network ID |
| `CAF_APP_PERSISTENT_DIR` | `/data` | IOx-provided persistent ZeroTier home |
| `ZT_BRIDGE` | `1` | Set to `0` for client-only operation |
| `ZT_WAN_IFACE` | `eth0` | Underlay interface, excluded from the bridge |
| `ZT_LAN_IFACE` | `eth1` | Unnumbered port to bridge |
| `ZT_BRIDGE_NAME` | `br0` | Name for a new Linux bridge |
| `ZT_MTU` | `1400` | Bridge and port MTU; verify the entire path |
| `ZT_START_TIMEOUT` | `180` | Timeout in seconds for each readiness phase |
| `ZT_REQUIRE_ENABLE_FILE` | `0` | Set to `1` to wait for `$CAF_APP_PERSISTENT_DIR/ENABLE-ZT` (or `/data/ENABLE-ZT`) before starting ZeroTier |

The entrypoint waits for the local API, joins the requested network and selects
its TAP by network ID from JSON output. It does not choose the first `zt…`
interface. It refuses to bridge the configured WAN, a numbered LAN or a LAN
already assigned to another bridge. Bridge mode disables managed addresses,
routes, default routes and DNS for the selected network before joining. It
brings up both ports and the bridge, forwards termination to the daemon, and
exits on daemon failure or a disappearing TAP. Configure IOx supervision for
your desired restart policy; network recovery still needs an end-to-end test.

## Persistent identity and upgrades

Keep ZeroTier state in the IOx persistent directory. For a fresh node, let
ZeroTier generate a new identity there. For a migration, privately back up the
existing **upstream** ZeroTier home, stop the source daemon, restore the state
into the destination persistent directory and restrict it to the application
owner. Never run two instances with the same identity at once. Check any
`local.conf` against upstream documentation; do not copy private-fork settings.
The package does not import identity or API secrets from environment variables.

For a staged migration, set `ZT_REQUIRE_ENABLE_FILE=1`. The container can start
without starting ZeroTier; restore state and create `ENABLE-ZT` only when ready.
Remove that file before a later gated restart if the destination must stay
inactive. A rollback must stop the destination before restarting the source.
Keep backups outside the repository and build context.

## Development and publication

```sh
shellcheck entrypoint.sh mkIOx.sh redeploy.sh
python3 -m unittest discover -s tests -v
git add <reviewed-files>
python3 scripts/check-public-files.py
git diff --cached --check
```

CI checks scripts, conversion and lifecycle behavior, scans tracked content,
and builds a Linux image. Mocked lifecycle tests do not establish forwarding
on a router. The publication check permits documentation addresses and the
netmasks used by examples; it rejects other IP literals and private state paths
without printing their values. Manually review network/node IDs, hostnames,
MAC addresses, logs, screenshots and prose as well. Never commit live output,
credentials, identity files, packet captures or site-specific configuration.

## References

- [ZeroTier: containers](https://docs.zerotier.com/docker/)
- [ZeroTier: L2 bridging](https://docs.zerotier.com/bridging/)
- [Cisco: IOx package descriptor](https://developer.cisco.com/docs/iox/package-descriptor/)
- [Cisco: Docker-style IOx applications](https://developer.cisco.com/docs/iox/overview/)
- [Cisco: ioxclient Docker commands](https://developer.cisco.com/docs/iox/docker-commands/)
