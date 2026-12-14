#!/usr/bin/python3 -I
"""Root-owned sudo broker. Install this whole module directory root-owned before enabling.

No caller-supplied unit properties, programs or paths are accepted. The command runs
as a transient DynamicUser, with a private root view built from host OS utilities.
"""
import json
import os
import re
import subprocess
import sys
from pathlib import Path


def unit_name(value):
    if not re.fullmatch(r"dgx-bash-[0-9a-f]{32}", value):
        raise ValueError("Invalid unit name")
    return value


def command(unit, boot):
    # TemporaryFileSystem hides host /run (Docker sockets, service credentials), /tmp and /var.
    properties = [
        "DynamicUser=yes", "ProtectSystem=strict", "ProtectHome=yes",
        "PrivateNetwork=yes", "PrivateDevices=yes", "PrivateTmp=yes",
        "NoNewPrivileges=yes", "CapabilityBoundingSet=", "RestrictSUIDSGID=yes",
        "RestrictNamespaces=yes", "ProtectKernelTunables=yes", "ProtectKernelModules=yes",
        "ProtectControlGroups=yes", "ProtectProc=invisible", "ProcSubset=pid",
        "RestrictAddressFamilies=AF_UNIX", "UMask=0077", "TasksMax=64",
        "MemoryMax=3G", "MemorySwapMax=0", "CPUQuota=800%", "RuntimeMaxSec=185",
        "KillMode=control-group", "TimeoutStopSec=2", "SendSIGKILL=yes",
        "TemporaryFileSystem=/run:rw,size=192M /var:ro /etc:ro /tmp:rw,size=64M "
        "/var/tmp:rw,size=64M /work:rw,size=512M,mode=1777", "WorkingDirectory=/work",
        "InaccessiblePaths=-/root -/mnt -/media -/srv -/opt",
    ]
    cmd = ["/usr/bin/systemd-run", "--quiet", "--wait", "--pipe", "--collect",
           "--service-type=exec", "--unit=" + unit]
    for prop in properties:
        cmd += ["--property=" + prop]
    return cmd + ["--setenv=HOME=/work", "--setenv=PATH=/usr/bin:/bin",
                  "/usr/bin/python3", "-I", "-c", boot]


def main():
    if os.geteuid() != 0 or len(sys.argv) != 3:
        raise ValueError("Usage: host_bash.py run|stop dgx-bash-<uuid>")
    action, unit = sys.argv[1], unit_name(sys.argv[2])
    if action == "stop":
        return subprocess.run(["/usr/bin/systemctl", "stop", unit + ".service"], timeout=15).returncode
    if action != "run":
        raise ValueError("Invalid action")
    # Imported only from the root-owned installed directory, never a user checkout.
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from sandbox_server import BOOT, MAX_EXEC_BODY, MAX_CODE_BYTES
    data = sys.stdin.buffer.read(MAX_EXEC_BODY + 1)
    if len(data) > MAX_EXEC_BODY:
        raise ValueError("Request too large")
    request = json.loads(data)
    if request.get("shell") is not True or not isinstance(request.get("code"), str):
        raise ValueError("Only bash requests are supported")
    if len(request["code"].encode()) > MAX_CODE_BYTES:
        raise ValueError("Command too large")
    return subprocess.run(command(unit, BOOT), input=data, env={"PATH": "/usr/bin:/bin"}).returncode


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(str(error), file=sys.stderr)
        sys.exit(1)
