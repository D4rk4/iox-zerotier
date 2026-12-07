#!/usr/bin/env python3
"""Check staged/tracked text for accidental addresses and private state paths.

This is a publication guard, not a substitute for reviewing the diff. It scans
only the current index, never local deployment files or historical commits.
"""
import ipaddress
from pathlib import PurePosixPath
import re
import subprocess
import sys

DOCUMENTATION = tuple(ipaddress.ip_network(value) for value in (
    "192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24", "2001:db8::/32",
))
IPV4 = re.compile(r"(?<![\w.])(?:\d{1,3}\.){3}\d{1,3}(?![\w.])")
# IPv6 candidates are parsed with ipaddress to discard ordinary punctuation.
IPV6 = re.compile(r"(?<![\w:])[0-9a-fA-F:]*:[0-9a-fA-F:]+(?:%[\w.-]+)?(?![\w:])")
STATE = {"identity.secret", "identity.public", "authtoken.secret", "local.conf", "activate.json", "package.yaml", ".env"}
BLOCKED_DIRS = {"data", "state", "networks.d", "moons.d", "dist", "build"}


def allowed(address):
    # Netmasks/wildcard masks used in the public IOS configuration template.
    if str(address) in {"255.255.255.0", "255.255.255.252", "0.0.0.3"}:
        return True
    return any(address.version == block.version and address in block for block in DOCUMENTATION)


def main():
    failures = []
    names = subprocess.check_output(["git", "ls-files", "-z"]).split(b"\0")
    for raw_name in filter(None, names):
        name = raw_name.decode()
        path = PurePosixPath(name)
        if path.name in STATE or BLOCKED_DIRS.intersection(path.parts) or path.suffix in {".tar", ".gz", ".pcap", ".pcapng", ".log"}:
            failures.append(f"{name}: private/generated file path")
            continue
        content = subprocess.check_output(["git", "show", ":" + name])
        try:
            lines = content.decode().splitlines()
        except UnicodeDecodeError:
            failures.append(f"{name}: binary content requires manual review")
            continue
        for number, line in enumerate(lines, 1):
            for match in [*IPV4.finditer(line), *IPV6.finditer(line)]:
                try:
                    address = ipaddress.ip_address(match.group())
                except ValueError:
                    continue
                if not allowed(address):
                    failures.append(f"{name}:{number}: non-documentation IP literal")
            if re.search(r"-----BEGIN (?:OPENSSH |RSA |EC )?PRIVATE KEY-----", line):
                failures.append(f"{name}:{number}: private key marker")
    if failures:
        print("\n".join(sorted(set(failures))), file=sys.stderr)
        return 1
    print("Public-file checks passed (current index). Review identifiers and prose separately.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
