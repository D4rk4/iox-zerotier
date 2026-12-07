"""Lifecycle tests with fake network commands; no live network is joined."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).parents[1]
NETWORK = "0123456789abcdef"
FAKE = r'''#!/usr/bin/env python3
import json, os, signal, sys, time
from pathlib import Path
name = Path(sys.argv[0]).name
args = sys.argv[1:]
root = Path(os.environ["FAKE_ROOT"])
with (root / "calls").open("a") as out:
    out.write(json.dumps([name, *args]) + "\n")
if name == "zerotier-one":
    (root / "daemon-pid").write_text(str(os.getpid()))
    def stop(*unused):
        (root / "terminated").touch()
        sys.exit(0)
    signal.signal(signal.SIGTERM, stop)
    if os.environ.get("DAEMON_FAIL"):
        sys.exit(7)
    while True:
        time.sleep(0.05)
elif name == "zerotier-cli":
    assert args[0] == "-D" + os.environ["CAF_APP_PERSISTENT_DIR"]
    if "info" in args:
        sys.exit(1 if os.environ.get("API_FAIL") else 0)
    if "listnetworks" in args:
        print(json.dumps([
            {"nwid": "fedcba9876543210", "status": "OK", "portDeviceName": "ztwrong"},
            {"nwid": "0123456789abcdef", "status": "ACCESS_DENIED" if os.environ.get("DENIED") else "OK", "portDeviceName": "ztright"}
        ]))
elif name == "ip":
    if args[:4] == ["link", "show", "dev", "br0"]:
        sys.exit(1)
    if args[:2] == ["-j", "address"]:
        addr = [{"scope": "global"}] if os.environ.get("NUMBERED") else []
        print(json.dumps([{"ifname": "eth1", "addr_info": addr}]))
'''


@unittest.skipUnless(shutil.which("jq"), "jq is required")
class RuntimeTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # A character-device existence check is simulated on non-Linux hosts.
        # Commands are mocked; this does not test capabilities, TAP or forwarding.
        self.script = self.root / "entrypoint.sh"
        self.script.write_text((ROOT / "entrypoint.sh").read_text().replace("/dev/net/tun", "/dev/null"))
        for command in ("ip", "zerotier-one", "zerotier-cli"):
            path = self.bin / command
            path.write_text(FAKE)
            path.chmod(0o755)
        self.data = self.root / "persistent"
        self.data.mkdir()
        self.env = {**os.environ, "PATH": str(self.bin) + os.pathsep + os.environ["PATH"],
                    "FAKE_ROOT": str(self.root), "CAF_APP_PERSISTENT_DIR": str(self.data),
                    "ZT_NETWORK_ID": NETWORK, "ZT_START_TIMEOUT": "2"}
        self.process = None
        self.addCleanup(self.stop)

    def start(self, **env):
        self.process = subprocess.Popen(["sh", str(self.script)], env={**self.env, **env},
                                        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        return self.process

    def stop(self):
        if self.process is not None:
            if self.process.poll() is None:
                self.process.terminate()
            try:
                self.process.communicate(timeout=6)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.communicate()
                # Emergency cleanup only for a failing test.
                pid = self.root / "daemon-pid"
                if pid.exists():
                    try:
                        os.kill(int(pid.read_text()), 15)
                    except ProcessLookupError:
                        pass

    def calls(self):
        path = self.root / "calls"
        return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []

    def wait_for(self, predicate):
        deadline = time.monotonic() + 6
        while time.monotonic() < deadline:
            if predicate():
                return
            if self.process.poll() is not None:
                self.fail(self.process.communicate()[1])
            time.sleep(0.05)
        self.fail("Expected runtime state not reached")

    def test_exact_network_bridge_up_persistent_identity_and_termination(self):
        identity = self.data / "identity.secret"
        identity.write_text("synthetic-test-identity")
        self.start()
        self.wait_for(lambda: ["ip", "link", "set", "dev", "br0", "mtu", "1400", "up"] in self.calls())
        calls = self.calls()
        self.assertIn(["ip", "link", "set", "dev", "ztright", "master", "br0"], calls)
        self.assertNotIn(["ip", "link", "set", "dev", "ztwrong", "master", "br0"], calls)
        self.assertFalse(any("eth0" in call and "master" in call for call in calls))
        self.assertEqual(identity.read_text(), "synthetic-test-identity")
        self.assertEqual(identity.stat().st_mode & 0o777, 0o600)
        self.assertIn("allowManaged=0", (self.data / "networks.d" / (NETWORK + ".local.conf")).read_text())
        self.stop()
        self.assertEqual(self.process.returncode, 0)
        self.assertTrue((self.root / "terminated").exists())
        self.assertIn(["ip", "link", "del", "dev", "br0"], self.calls())

    def test_rejects_numbered_lan_before_starting_daemon(self):
        self.start(NUMBERED="1")
        _, error = self.process.communicate(timeout=5)
        self.assertNotEqual(self.process.returncode, 0)
        self.assertIn("unnumbered", error)
        self.assertFalse((self.root / "daemon-pid").exists())

    def test_rejects_wan_as_bridge_port(self):
        self.start(ZT_LAN_IFACE="eth0")
        _, error = self.process.communicate(timeout=5)
        self.assertIn("distinct", error)
        self.assertNotEqual(self.process.returncode, 0)

    def test_daemon_start_failure_is_not_an_infinite_wait(self):
        self.start(DAEMON_FAIL="1", API_FAIL="1")
        _, error = self.process.communicate(timeout=5)
        self.assertIn("exited during startup", error)
        self.assertNotEqual(self.process.returncode, 0)

    def test_unauthorized_network_times_out_without_creating_bridge(self):
        self.start(DENIED="1")
        _, error = self.process.communicate(timeout=6)
        self.assertIn("authorize the member", error)
        self.assertNotEqual(self.process.returncode, 0)
        self.assertFalse(any(call[:3] == ["ip", "link", "add"] for call in self.calls()))
        self.assertTrue((self.root / "terminated").exists())

    def test_client_only_mode_does_not_create_bridge(self):
        self.start(ZT_BRIDGE="0")
        self.wait_for(lambda: any("join" in call for call in self.calls()))
        self.stop()
        self.assertFalse(any(call[0] == "ip" for call in self.calls()))

    def test_enable_gate_waits_before_starting_daemon(self):
        self.start(ZT_REQUIRE_ENABLE_FILE="1")
        time.sleep(0.3)
        self.assertFalse((self.root / "daemon-pid").exists())
        (self.data / "ENABLE-ZT").touch()
        self.wait_for(lambda: (self.root / "daemon-pid").exists())
        self.stop()
        self.assertTrue((self.root / "terminated").exists())

    def test_invalid_network_is_rejected(self):
        self.start(ZT_NETWORK_ID="changeme")
        _, error = self.process.communicate(timeout=5)
        self.assertIn("hexadecimal", error)
        self.assertNotEqual(self.process.returncode, 0)
