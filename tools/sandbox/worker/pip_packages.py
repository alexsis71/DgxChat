"""Runs inside the sandbox image. Resolve wheels, or install an approved wheel set offline."""
import email
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import resource
import signal
import stat
import subprocess
import sys
import time
import zipfile

MAX_DOWNLOAD = 128 * 1024 ** 2
MAX_INSTALLED = 256 * 1024 ** 2
MAX_WHEELS = 64


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def run_pip(arguments, limit, byte_limit):
    log = Path("/work/pip.log")
    resource.setrlimit(resource.RLIMIT_FSIZE, (64 * 1024 ** 2, 64 * 1024 ** 2))
    with log.open("wb") as output:
        env = dict(os.environ, PIP_CONFIG_FILE=os.devnull)
        proc = subprocess.Popen([sys.executable, "-I", "-m", "pip", "--isolated", "--disable-pip-version-check", "--no-input",
                                 *arguments], stdout=output, stderr=output, start_new_session=True, env=env)
        deadline = time.monotonic() + limit
        problem = ""
        while proc.poll() is None:
            size = sum(p.stat().st_size for p in Path("/stage").rglob("*") if p.is_file())
            if size > byte_limit or time.monotonic() >= deadline:
                problem = "pip storage budget exceeded" if size > byte_limit else "pip time budget exceeded"
                os.killpg(proc.pid, signal.SIGKILL)
                break
            time.sleep(0.1)
        proc.wait()
        if sum(p.stat().st_size for p in Path("/stage").rglob("*") if p.is_file()) > byte_limit:
            problem = "pip storage budget exceeded"
    if problem or proc.returncode:
        raise ValueError(problem or log.read_text(errors="replace")[-4000:])


def main():
    os.umask(0o022)
    request = json.load(sys.stdin)
    stage = Path("/stage")
    if request["phase"] == "resolve":
        wheels = stage / "wheels"
        wheels.mkdir()
        run_pip(["download", "--quiet", "--no-cache-dir", "--only-binary=:all:",
                 "--index-url", "https://pypi.org/simple", "--dest", str(wheels), *request["requirements"]],
                85, MAX_DOWNLOAD)
        packages, unpacked = [], 0
        for path in sorted(wheels.iterdir()):
            if path.suffix != ".whl" or len(packages) >= MAX_WHEELS:
                raise ValueError("Only wheel packages are supported, at most 64")
            with zipfile.ZipFile(path) as archive:
                metadata = []
                for info in archive.infolist():
                    parts = PurePosixPath(info.filename).parts
                    if (not parts or info.filename.startswith("/") or ".." in parts or "\\" in info.filename
                            or stat.S_ISLNK(info.external_attr >> 16)):
                        raise ValueError("Unsafe wheel resource path")
                    unpacked += info.file_size
                    if info.filename.endswith(".dist-info/METADATA"):
                        metadata.append(info.filename)
                if len(metadata) != 1 or unpacked > MAX_INSTALLED:
                    raise ValueError("Invalid metadata or installed package budget exceeded")
                message = email.message_from_bytes(archive.read(metadata[0]))
                packages.append({"name": message["Name"], "version": message["Version"], "file": path.name,
                                 "sha256": digest(path), "bytes": path.stat().st_size})
        print(json.dumps({"packages": packages, "installed_bytes_estimate": unpacked,
                          "download_bytes": sum(p["bytes"] for p in packages)}))
    elif request["phase"] == "install":
        wheels = Path("/wheels")
        paths = []
        for package in request["packages"]:
            path = wheels / package["file"]
            if path.parent != wheels or digest(path) != package["sha256"]:
                raise ValueError("Approved wheel hash mismatch")
            paths.append(str(path))
        run_pip(["install", "--quiet", "--no-index", "--no-deps", "--no-cache-dir", "--no-compile",
                 "--ignore-installed", "--only-binary=:all:", "--target", "/stage/site", *paths],
                115, MAX_INSTALLED + 4 * 1024 ** 2)
        print(json.dumps({"installed": True}))
    else:
        raise ValueError("Unknown pip worker phase")


if __name__ == "__main__":
    try:
        main()
    except Exception as error:
        print(str(error)[-4000:], file=sys.stderr)
        sys.exit(1)
