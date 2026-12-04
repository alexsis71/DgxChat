"""Approved, immutable Python environments per conversation. Pip executes only in Docker."""
import hashlib
import ipaddress
import json
import logging
import os
from pathlib import Path
import re
import shutil
import subprocess
import threading
import time
import uuid

from shared_chats import ApiError

try:
    from packaging.requirements import Requirement, InvalidRequirement
    from packaging.utils import canonicalize_name
    from packaging.version import Version
except ImportError:
    Requirement = None

RESOLVE_SECONDS = 90
APPROVAL_SECONDS = 120
INSTALL_SECONDS = 120
MAX_CACHE_BYTES = 2 * 1024 ** 3
MAX_PLAN_BYTES = 128 * 1024 ** 2
TERMINAL = {"installed", "failed", "cancelled", "denied", "expired"}
POLICY_FILE = Path("/run/dgx-sandbox-pip.json")
NETWORK = "dgx-sandbox-pip-net"


def validate_packages(packages):
    if Requirement is None:
        raise ApiError(503, "Server requires python3-packaging to validate PEP 508 requirements")
    if not isinstance(packages, list) or not 1 <= len(packages) <= 16:
        raise ApiError(400, "packages must contain 1 to 16 PEP 508 requirements")
    result, names = [], set()
    for value in packages:
        if not isinstance(value, str) or len(value) > 200 or "\n" in value or "\r" in value:
            raise ApiError(400, "Invalid Python package requirement")
        try:
            parsed = Requirement(value)
        except InvalidRequirement as error:
            raise ApiError(400, "Invalid PEP 508 requirement") from error
        if parsed.url or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", parsed.name):
            raise ApiError(400, "URL, git, archive and local package sources are forbidden")
        name = canonicalize_name(parsed.name)
        if name in names:
            raise ApiError(400, "Duplicate package requirement")
        names.add(name)
        result.append(str(parsed))
    return result


def session_key(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", value):
        raise ApiError(400, "A valid conversation session is required")
    shared = re.fullmatch(r"s([0-9]+)-[0-9]+", value)
    return "s%s-0" % shared[1] if shared else value


def atomic_json(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + "." + uuid.uuid4().hex + ".tmp")
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def network_policy():
    try:
        info = POLICY_FILE.stat()
        if info.st_uid != 0 or info.st_mode & 0o022 or time.time() - info.st_mtime > 90:
            raise ValueError("stale or untrusted policy")
        policy = json.loads(POLICY_FILE.read_text())
        if policy["network"] != NETWORK:
            raise ValueError("network mismatch")
        if set(policy["hosts"]) != {"pypi.org", "files.pythonhosted.org"}:
            raise ValueError("unexpected index hosts")
        for addresses in policy["hosts"].values():
            if not isinstance(addresses, list) or not addresses or any(
                    not isinstance(ip, str) or not isinstance(ipaddress.ip_address(ip), ipaddress.IPv4Address)
                    or not ipaddress.ip_address(ip).is_global for ip in addresses):
                raise ValueError("invalid index addresses")
        return policy["hosts"]
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ApiError(503, "PyPI network policy is unavailable; refresh the root-managed pip network service") from error


class PipEnvironments:
    def __init__(self, root, image, execute, enabled=False):
        self.root = Path(root)
        self.image = image
        self.execute = execute
        self.enabled = enabled
        self.lock = threading.RLock()
        self.slots = threading.BoundedSemaphore(1)
        self.worker = (Path(__file__).parent / "worker/pip_packages.py").read_text()
        if enabled:
            if Requirement is None:
                raise ValueError("--allow-pip requires python3-packaging")
            try:
                network_policy()
            except ApiError as error:
                # Optional pip egress must not prevent the entire sandbox from starting.
                # create() rechecks the policy for every plan, including after recovery.
                logging.getLogger(__name__).warning('pip network policy unavailable at startup: %s', error.message)
            for path in self.root.glob("plans/*/state.json"):
                try:
                    job = json.loads(path.read_text())
                    assert job["id"] == path.parent.name and "state" in job
                except (ValueError, KeyError, TypeError, AssertionError):
                    path.rename(path.with_suffix('.corrupt'))
                    continue
                if job["state"] not in TERMINAL:
                    self._kill(job)
                    job.update(state="failed", error="Sandbox service restarted", finished=time.time())
                    self._save(job)
            threading.Thread(target=self._maintenance, daemon=True).start()

    def _maintenance(self):
        while True:
            time.sleep(60)
            try:
                with self.lock:
                    self._gc()
            except (OSError, ValueError, KeyError, TypeError):
                pass  # A corrupt/temporarily unavailable cache must not stop the request service.

    def _session_dir(self, session):
        return self.root / "sessions" / hashlib.sha256(session_key(session).encode()).hexdigest()

    def _image_id(self):
        try:
            result = subprocess.run(["docker", "image", "inspect", self.image, "--format", "{{.Id}}"],
                                    capture_output=True, text=True, timeout=5, check=True)
            return result.stdout.strip()
        except (OSError, subprocess.SubprocessError) as error:
            raise ApiError(503, "Sandbox image is unavailable") from error

    def _current(self, session):
        path = self._session_dir(session) / "current.json"
        if not path.exists():
            return None
        try:
            current = json.loads(path.read_text())
            if (not isinstance(current, dict) or not re.fullmatch(r"[0-9a-f]{32}", current["generation"])
                    or not isinstance(current["image"], str) or not isinstance(current["pins"], list)
                    or any(not isinstance(pin, str) for pin in current["pins"])):
                raise ValueError("Invalid environment manifest")
            return current
        except (ValueError, KeyError, TypeError) as error:
            raise ApiError(409, "Python environment manifest is damaged; administrator repair is required") from error

    def environment(self, session):
        if not session:
            return None
        with self.lock:
            current = self._current(session)
            if current is None:
                return None
            if current["image"] != self._image_id():
                raise ApiError(409, "Sandbox image changed; reinstall this conversation's Python packages")
            folder = self._session_dir(session) / current["generation"]
            if not folder.is_dir():
                raise ApiError(409, "Python package environment is missing; reinstall packages")
            os.utime(self._session_dir(session) / "current.json", None)
            return {"directory": str(folder), "image": current["image"]}

    def _job_dir(self, job):
        return self.root / "plans" / job["id"]

    def _save(self, job):
        atomic_json(self._job_dir(job) / "state.json", job)

    def _load(self, plan_id, session):
        if not isinstance(plan_id, str) or not re.fullmatch(r"pip_[0-9a-f]{32}", plan_id):
            raise ApiError(404, "pip plan not found")
        path = self.root / "plans" / plan_id / "state.json"
        if not path.is_file():
            raise ApiError(404, "pip plan not found")
        job = json.loads(path.read_text())
        if job["session"] != session_key(session):
            raise ApiError(403, "pip plan belongs to another conversation")
        if job["state"] == "approval_required" and time.time() > job["expires"]:
            job.update(state="expired", finished=time.time())
            self._save(job)
        return job

    def _public(self, job):
        return {k: v for k, v in job.items() if k not in ("requirements", "packages", "image", "base_generation", "container")}

    def _check_enabled(self):
        if not self.enabled:
            raise ApiError(403, "pip installation is disabled on this server")

    def create(self, packages, session):
        self._check_enabled()
        requested = validate_packages(packages)
        session = session_key(session)
        with self.lock:
            self._gc()
            for path in self.root.glob("plans/*/state.json"):
                other = json.loads(path.read_text())
                if other["session"] == session and other["state"] not in TERMINAL:
                    other = self._load(other["id"], session)
                    if other["state"] not in TERMINAL:
                        raise ApiError(409, "Another pip plan is pending for this conversation")
            current = self._current(session)
            base_generation = current["generation"] if current else None
            image = self._image_id()
            if current and current["image"] != image:
                current = None
            requirements = list(requested)
            replaced = {canonicalize_name(Requirement(r).name) for r in requested}
            if current:
                requirements += [pin for pin in current["pins"] if canonicalize_name(Requirement(pin).name) not in replaced]
            hosts = network_policy()
            if self._cache_size() > MAX_CACHE_BYTES - 512 * 1024 ** 2:
                raise ApiError(507, "pip cache budget is exhausted")
            job = {"id": "pip_" + uuid.uuid4().hex, "session": session, "requested": requested,
                   "requirements": requirements, "state": "resolving", "pins": [], "packages": [],
                   "image": image, "created": time.time(), "expires": 0,
                   "base_generation": base_generation,
                   "container": "dgxpip-" + uuid.uuid4().hex}
            self._save(job)
            threading.Thread(target=self._resolve, args=(job, hosts), daemon=True).start()
            return self._public(job)

    def get(self, plan_id, session):
        with self.lock:
            return self._public(self._load(plan_id, session))

    def decide(self, plan_id, session, approve, remember=False):
        self._check_enabled()
        with self.lock:
            job = self._load(plan_id, session)
            if approve and job["state"] in ("installing", "installed"):
                return self._public(job)  # Retrying an acknowledged decision never installs twice.
            if job["state"] != "approval_required":
                raise ApiError(409, "pip plan is no longer awaiting approval")
            if not approve:
                job.update(state="denied", finished=time.time())
            else:
                if remember:
                    path = self._session_dir(session) / "grants.json"
                    grant = json.loads(path.read_text()) if path.exists() else {}
                    pins = grant.get("pins", []) if grant.get("image") == job["image"] else []
                    atomic_json(path, {"image": job["image"], "pins": sorted(set(pins + job["pins"]))})
                job["state"] = "installing"
                threading.Thread(target=self._install, args=(job,), daemon=True).start()
            self._save(job)
            return self._public(job)

    def cancel(self, plan_id, session):
        with self.lock:
            job = self._load(plan_id, session)
            if job["state"] not in TERMINAL:
                job.update(state="cancelled", finished=time.time())
                self._save(job)
        self._kill(job)
        return self._public(job)

    def _kill(self, job):
        try:
            subprocess.run(["docker", "rm", "-f", job["container"]], capture_output=True, timeout=10)
        except (OSError, subprocess.SubprocessError):
            pass

    def _run_worker(self, job, phase, hosts=None):
        folder = self._job_dir(job) / phase
        folder.mkdir(mode=0o777)
        folder.chmod(0o777)
        cmd = ["docker", "run", "--rm", "-i", "--name", job["container"], "--network", NETWORK if hosts else "none",
               "--memory", "1g", "--memory-swap", "1g", "--cpus", "1", "--pids-limit", "64", "--read-only",
               "--cap-drop", "ALL", "--security-opt", "no-new-privileges", "--user",
               "%d:%d" % (getattr(os, "getuid", lambda: 65534)(), getattr(os, "getgid", lambda: 65534)()),
               "--tmpfs", "/work:rw,size=512m,mode=1777", "--workdir", "/work", "-e", "HOME=/work", "-e", "TMPDIR=/work",
               "-v", str(folder) + ":/stage:rw"]
        for host, addresses in (hosts or {}).items():
            cmd += ["--add-host", host + ":" + addresses[0]]
        if phase == "install":
            cmd += ["-v", str(self._job_dir(job) / "resolve/wheels") + ":/wheels:ro"]
        cmd += [job["image"], "python", "-I", "-c", self.worker]
        request = {"phase": phase, "requirements": job["requirements"], "packages": job["packages"]}
        stopped = threading.Event()
        def watch_cancel():
            while not stopped.wait(0.25):
                with self.lock:
                    cancelled = self._load(job["id"], job["session"])["state"] in TERMINAL
                if cancelled:
                    self._kill(job)
        watcher = threading.Thread(target=watch_cancel, daemon=True)
        watcher.start()
        try:
            result = self.execute(cmd, json.dumps(request).encode(), RESOLVE_SECONDS if hosts else INSTALL_SECONDS,
                                  lambda: self._kill(job), keep_out=64 * 1024, keep_err=8192, kill_after=256 * 1024)
        finally:
            stopped.set()
            watcher.join(timeout=11)
        if result.returncode or result.timed_out or result.overflow:
            raise ValueError(result.err.decode(errors="replace")[-4000:] or "pip operation timed out or failed")
        return json.loads(result.out)

    def _resolve(self, job, hosts):
        if not self.slots.acquire(timeout=1):
            self._fail(job, "Another pip operation is running; retry later")
            return
        autostart = False
        try:
            result = self._run_worker(job, "resolve", hosts)
            with self.lock:
                latest = self._load(job["id"], job["session"])
                if latest["state"] != "resolving":
                    return
                packages = result["packages"]
                if len(packages) > 64:
                    raise ValueError("Too many resolved wheels")
                pins = []
                for package in packages:
                    name, version = package["name"], package["version"]
                    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]*", name):
                        raise ValueError("Invalid wheel package name")
                    pins.append(canonicalize_name(name) + "==" + str(Version(version)))
                if len({pin.split("==", 1)[0] for pin in pins}) != len(pins):
                    raise ValueError("Duplicate resolved package")
                job.update(result)
                job["pins"] = sorted(pins)
                job.update(state="approval_required", expires=time.time() + APPROVAL_SECONDS)
                grant_path = self._session_dir(job["session"]) / "grants.json"
                grant = json.loads(grant_path.read_text()) if grant_path.exists() else {}
                if not job["pins"]:
                    job.update(state="installed", finished=time.time())
                elif grant.get("image") == job["image"] and set(job["pins"]).issubset(grant.get("pins", [])):
                    job["state"] = "installing"
                    autostart = True
                self._save(job)
        except Exception as error:
            self._fail(job, str(error))
        finally:
            self.slots.release()
        if autostart:
            threading.Thread(target=self._install, args=(job,), daemon=True).start()

    def _install(self, job):
        if not self.slots.acquire(timeout=1):
            self._fail(job, "Another pip operation is running; retry later")
            return
        try:
            with self.lock:
                if self._load(job["id"], job["session"])["state"] != "installing":
                    return
                current = self._current(job["session"])
                generation = current["generation"] if current else None
                if generation != job["base_generation"]:
                    raise ValueError("Conversation environment changed; prepare a new plan")
            self._run_worker(job, "install")
            with self.lock:
                if self._load(job["id"], job["session"])["state"] != "installing":
                    return
                folder = self._session_dir(job["session"])
                folder.mkdir(parents=True, exist_ok=True)
                generation = uuid.uuid4().hex
                os.replace(self._job_dir(job) / "install/site", folder / generation)
                atomic_json(folder / "current.json", {"image": job["image"], "generation": generation, "pins": job["pins"]})
                job.update(state="installed", finished=time.time())
                self._save(job)
        except Exception as error:
            self._fail(job, str(error))
        finally:
            self.slots.release()

    def _fail(self, job, error):
        with self.lock:
            latest = self._load(job["id"], job["session"])
            if latest["state"] not in TERMINAL:
                latest.update(state="failed", error=error[-4000:], finished=time.time())
                self._save(latest)

    def _cache_size(self):
        total = 0
        for path in self.root.rglob("*"):
            try:
                if path.is_file():
                    total += path.stat().st_size
            except FileNotFoundError:
                pass  # Atomic installation may move a generation while accounting runs.
        return total

    def _gc(self):
        now = time.time()
        for path in self.root.glob("plans/*/state.json"):
            job = json.loads(path.read_text())
            if job["state"] == "approval_required" and now > job["expires"]:
                job.update(state="expired", finished=now)
                self._save(job)
            if job["state"] in TERMINAL and now - job.get("finished", now) > 600:
                shutil.rmtree(path.parent)
        for path in self.root.glob("sessions/*/current.json"):
            if now - path.stat().st_mtime > 7 * 24 * 3600:
                shutil.rmtree(path.parent)
                continue
            current = json.loads(path.read_text())["generation"]
            for folder in path.parent.iterdir():
                if folder.is_dir() and folder.name != current and now - folder.stat().st_mtime > 600:
                    shutil.rmtree(folder)
        for path in self.root.glob("sessions/*/grants.json"):
            if not (path.parent / "current.json").exists() and now - path.stat().st_mtime > 7 * 24 * 3600:
                shutil.rmtree(path.parent)
