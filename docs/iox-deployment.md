# IOx deployment with routed VirtualPortGroups

Use a separate lab instance first. Have console access and a persistent-state
backup. Confirm that IOx, application hosting, the requested resources and the
Docker options are available on the target platform. An isolated C8000v / IOx
1.20 lab demonstrated TAP and Linux bridge creation and bidirectional ARP and
untagged unicast for multiple MAC addresses through a routed VPG, including
1500-byte DF probes. The reduced-capability test used NET_ADMIN and NET_RAW
without SYS_ADMIN. That validates those primitives, not every IOS XE version,
this new image, VLAN trunks, arbitrary EtherTypes, multicast, throughput or a
complete ZeroTier migration.

## Preflight

```text
show version
show iox-service
show app-hosting infra
show app-hosting list
```

Check disk headroom for the package, expanded image and persistent data. Enable
IOx if required and wait for CAF/IOx services to be ready before installing.

## Routed VPG example

The addresses below are documentation-only. Substitute locally, including your
network ID. VPG and app IDs are examples; check for existing objects first.
No router routing protocol is enabled by this template.

```text
configure terminal
 iox
 interface VirtualPortGroup0
  description IOx routed underlay
  ip address 192.0.2.1 255.255.255.252
  no shutdown
 interface VirtualPortGroup1
  description IOx overlay L2 endpoint
  ip address 198.51.100.1 255.255.255.0
  ip mtu 1400
  no shutdown
 app-hosting appid ZeroTier
  app-vnic gateway0 virtualportgroup 0 guest-interface 0
   guest-ipaddress 192.0.2.2 netmask 255.255.255.252
  app-vnic gateway1 virtualportgroup 1 guest-interface 1
  app-default-gateway 192.0.2.1 guest-interface 0
  app-resource docker
   run-opts 1 "--cap-add=NET_ADMIN --device=/dev/net/tun:/dev/net/tun"
   run-opts 2 "-e ZT_NETWORK_ID=<YOUR_NETWORK_ID> -e ZT_MTU=1400"
end
```

Keep guest interface 1 unnumbered. The VPG1 address belongs to IOS XE, not the
container's `eth1`. Some releases expose different app-hosting syntax or
activation fields; check CLI help and your platform's documentation. If using
an `ioxclient` activation payload, edit the example's VPG names to match the
networks actually exposed by the platform and configure runtime options too.

The underlay needs a working Internet route and return path. On a NAT gateway,
merge a narrowly scoped rule for the guest subnet into your existing policy;
for example, mark VPG0 as NAT inside, the actual egress as NAT outside, and use
an ACL limited to `192.0.2.0 0.0.0.3` after substituting local values. Configure
DNS through app-hosting if required. Do not replace existing NAT, firewall or
routing policies with a generic example. Validate ZeroTier UDP connectivity
and peer paths in your environment; a declared UDP port is not a NAT policy.

Copy `dist/zerotier.tar` to bootflash through your normal management workflow:

```text
app-hosting install appid ZeroTier package bootflash:zerotier.tar
app-hosting activate appid ZeroTier
app-hosting start appid ZeroTier
show app-hosting detail appid ZeroTier
app-hosting connect appid ZeroTier session
```

On ZeroTier Central, authorize the member, enable bridging and disable its
automatic IP assignment. Check that network flow rules allow the Ethernet
traffic required by your design. The bridge node itself remains unnumbered on
the overlay; test against the router's VPG1 address or a remote endpoint.

## Validate inside the container

Run locally; outputs contain deployment information and must not be published
without redaction.

```sh
ZT_HOME=${CAF_APP_PERSISTENT_DIR:-/data}
zerotier-cli "-D$ZT_HOME" info
zerotier-cli "-D$ZT_HOME" -j listnetworks
zerotier-cli "-D$ZT_HOME" peers
ip -br link
ip -br address
ip route
bridge link
bridge fdb show br br0
```

A running process or `ONLINE` status proves neither bridging nor reachability
behind the member. Verify all of the following:

- The selected network is authorized and its exact TAP is attached to `br0`.
- `eth0` keeps its default route; `eth1` and the TAP have no managed L3 address.
- `br0` and both bridge ports are up. Allow time for STP convergence.
- ARP works in both directions and the FDB learns multiple remote MAC addresses.
- Unicast and required broadcast/multicast reach the actual remote endpoints.
- Any intended routing-protocol neighbors establish across the overlay.
- DF probes at the selected MTU work end to end; local VPG tests alone do not
  prove the underlay path can carry that size efficiently.
- App stop/start and router reboot preserve identity and restore forwarding.
- CPU, memory, packet loss and throughput meet the deployment's requirements.

Use a loop-free topology. STP on the Linux bridge is not a guarantee of loop
prevention across every overlay path. Evaluate your broadcast domain and
multicast behavior explicitly. Do not globally disable bridge firewall hooks
as a generic troubleshooting step.

## Upgrade and rollback

Keep a private backup of persistent ZeroTier state and the previous package.
Use an application upgrade, not uninstall/reinstall, when preserving identity.
Verify the actual persistent mount and permissions before and after the
upgrade. Configure a gated start for identity moves; stop the old daemon before
allowing the new one to start. If acceptance checks fail, stop the new instance,
restore the prior package/state as needed, and only then start the old instance.
Persist router configuration after validating the intended final deployment.

## Packaging troubleshooting

`Mandatory layer blobs is missing` indicates that an older loader interpreted
the newer Docker-save layout as legacy layer directories. Rebuild with
`mkIOx.sh`, which normalizes the archive. The converter requires one tagged
Linux AMD64 image and rejects a pure OCI layout, wrong architecture, duplicate
members and layer digest mismatches. Re-export a single image with
`docker image save`; do not manually rename compressed blobs to `layer.tar`.
