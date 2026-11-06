"""Read-only host telemetry. No shell, caller-supplied arguments, or privileged helper."""
import csv
import datetime
import io
import os
from pathlib import Path
import subprocess
import time


TOOL = {"type": "function", "function": {
    "name": "dgx_status",
    "description": "Read current DGX host GPU, RAM, swap, CPU load and Docker container states. Use this for server "
                   "health questions instead of run_bash. Byte counters are in bytes, CPU/GPU utilization in percent. "
                   "Null counters are unavailable, not zero. This tool only reads status and takes no arguments.",
    "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}}


def run_command(args):
    result = subprocess.run(args, capture_output=True, text=True, timeout=5)
    if result.returncode:
        raise ValueError(result.stderr.strip()[:400] or "Command failed")
    return result.stdout


def number(value):
    try:
        return float(value.strip())
    except ValueError:
        return None


def gpu_status():
    output = run_command([
        "nvidia-smi", "--query-gpu=index,name,driver_version,temperature.gpu,utilization.gpu,memory.total,memory.used",
        "--format=csv,noheader,nounits"])
    devices = []
    for row in csv.reader(io.StringIO(output), skipinitialspace=True):
        if len(row) != 7:
            raise ValueError("Unexpected nvidia-smi output")
        total, used = number(row[5]), number(row[6])
        devices.append({"index": int(row[0]), "name": row[1], "driver_version": row[2],
                        "temperature_c": number(row[3]), "utilization_percent": number(row[4]),
                        "memory_total_bytes": int(total * 1024 ** 2) if total is not None else None,
                        "memory_used_bytes": int(used * 1024 ** 2) if used is not None else None})
    if not devices:
        raise ValueError("No GPU reported by nvidia-smi")
    return {"devices": devices}


def memory_status():
    fields = {}
    for line in Path("/proc/meminfo").read_text().splitlines():
        key, value = line.split(":", 1)
        fields[key] = int(value.split()[0]) * 1024
    total, available = fields["MemTotal"], fields["MemAvailable"]
    return {"total_bytes": total, "available_bytes": available, "used_bytes": total - available,
            "swap_total_bytes": fields["SwapTotal"],
            "swap_used_bytes": fields["SwapTotal"] - fields["SwapFree"]}


def cpu_ticks():
    values = [int(n) for n in Path("/proc/stat").read_text().splitlines()[0].split()[1:]]
    # guest/guest_nice are already included in user/nice. Count each tick once.
    return sum(values[:8]), values[3] + (values[4] if len(values) > 4 else 0)


def cpu_status():
    total_before, idle_before = cpu_ticks()
    time.sleep(0.2)
    total_after, idle_after = cpu_ticks()
    total = total_after - total_before
    busy = round(100 * (1 - (idle_after - idle_before) / total), 1) if total > 0 else None
    return {"logical_cpus": os.cpu_count(), "busy_percent": busy, "sample_seconds": 0.2,
            "load_average_1_5_15": list(os.getloadavg()),
            "uptime_seconds": float(Path("/proc/uptime").read_text().split()[0])}


def container_status():
    output = run_command(["docker", "ps", "--all", "--format",
                          "{{.Names}}\t{{.State}}\t{{.Status}}\t{{.Image}}"])
    lines = output.splitlines()
    items = []
    for line in lines[:64]:
        parts = line.split("\t", 3)
        if len(parts) != 4:
            raise ValueError("Unexpected docker ps output")
        items.append(dict(zip(("name", "state", "status", "image"), parts)))
    return {"items": items, "total": len(lines), "truncated": len(lines) > 64}


def collect():
    result = {"scope": "dgx_host", "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    for name, read in (("gpu", gpu_status), ("memory", memory_status),
                       ("cpu", cpu_status), ("containers", container_status)):
        try:
            result[name] = dict(ok=True, **read())
        except (OSError, ValueError, KeyError, IndexError, subprocess.SubprocessError) as error:
            result[name] = {"ok": False, "error": str(error)[:400]}
    return result
