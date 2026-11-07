#!/usr/bin/python3
"""Root-managed HTTPS egress allowlist for the two official PyPI hosts."""
import ipaddress
import json
import os
from pathlib import Path
import re
import shlex
import socket
import subprocess
import sys
import tempfile
import uuid

NETWORK = "dgx-sandbox-pip-net"
BRIDGE = "dgxsbxpip0"
READY = Path("/run/dgx-sandbox-pip.json")


def run(*args):
    return subprocess.run(args, capture_output=True, text=True, check=True, timeout=20).stdout


def main():
    if os.geteuid() != 0:
        raise SystemExit("Root is required")
    if sys.argv[1:] == ["stop"]:
        READY.unlink(missing_ok=True)
        return
    hosts = {}
    for host in ("pypi.org", "files.pythonhosted.org"):
        addresses = sorted({r[4][0] for r in socket.getaddrinfo(host, 443, family=socket.AF_INET)})
        if not addresses or any(not ipaddress.ip_address(ip).is_global for ip in addresses):
            raise ValueError("PyPI did not resolve to public IPv4 addresses")
        hosts[host] = addresses
    found = subprocess.run(["docker", "network", "inspect", NETWORK], capture_output=True, text=True)
    if found.returncode:
        run("docker", "network", "create", "--driver", "bridge", "--subnet", "172.30.100.0/24",
            "-o", "com.docker.network.bridge.name=" + BRIDGE,
            "-o", "com.docker.network.bridge.enable_icc=false", NETWORK)
    else:
        info = json.loads(found.stdout)[0]
        if info["Driver"] != "bridge" or info["Options"].get("com.docker.network.bridge.name") != BRIDGE:
            raise ValueError("Existing pip network has unexpected topology")
    chain = "DGXPIP-" + uuid.uuid4().hex[:8]
    run("iptables", "-N", chain)
    installed = False
    try:
        run("iptables", "-A", chain, "-p", "tcp", "-m", "connlimit", "--connlimit-above", "50", "-j", "DROP")
        for address in sorted({ip for addresses in hosts.values() for ip in addresses}):
            run("iptables", "-A", chain, "-d", address, "-p", "tcp", "--dport", "443", "-j", "RETURN")
        run("iptables", "-A", chain, "-j", "DROP")
        run("iptables", "-I", "DOCKER-USER", "1", "-i", BRIDGE, "-j", chain)
        installed = True
        # New rules are complete before replacing the previous allowlist.
        for line in run("iptables", "-S", "DOCKER-USER").splitlines():
            args = shlex.split(line)
            if (args[:2] == ["-A", "DOCKER-USER"] and "-i" in args and "-j" in args
                    and args[args.index("-i") + 1] == BRIDGE):
                previous = args[args.index("-j") + 1]
                if previous != chain and re.fullmatch(r"DGXPIP-[0-9a-f]{8}", previous):
                    run("iptables", "-D", "DOCKER-USER", *args[2:])
                    run("iptables", "-F", previous)
                    run("iptables", "-X", previous)
        for command in (("iptables", "INPUT"), ("ip6tables", "FORWARD")):
            check = subprocess.run([command[0], "-C", command[1], "-i", BRIDGE, "-j", "DROP"], capture_output=True)
            if check.returncode:
                run(command[0], "-I", command[1], "1", "-i", BRIDGE, "-j", "DROP")
        with tempfile.NamedTemporaryFile(mode="w", dir="/run", delete=False) as stream:
            json.dump({"network": NETWORK, "hosts": hosts}, stream)
            temp = Path(stream.name)
        temp.chmod(0o644)
        os.replace(temp, READY)
    finally:
        if not installed:
            subprocess.run(["iptables", "-F", chain], capture_output=True)
            subprocess.run(["iptables", "-X", chain], capture_output=True)


if __name__ == "__main__":
    main()
