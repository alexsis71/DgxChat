"""Switch only the DGX image service and retain both Docker containers."""
import argparse
import contextlib
import fcntl
import json
import re
from pathlib import Path
import subprocess
import sys
import time
import urllib.request

HOME = Path.home()
ROOT = Path(__file__).resolve().parent
LOCK = HOME / "model-switch/llama-swap-v273/image-memory.lock"
MODELS = HOME / "comfyui-qwenimage21-20261119/models"
ACTIVE = "qwen-image-sd"
PROFILES = {"comfy": "qwen-image-comfy-api-standby", "q8": "qwen-image-q8-fallback"}
URL = "http://127.0.0.1:8010/sdcpp/v1"


def load_model_control():
    """Реестр текстовых контейнеров — из model_control.py (репозиторий или развёрнутый каталог рядом с lock)."""
    for directory in (ROOT.parent / "llama-swap", HOME / "model-switch/llama-swap-v273"):
        if (directory / "model_control.py").is_file():
            sys.path.insert(0, str(directory))
            import model_control
            return model_control
    raise RuntimeError("model_control.py registry not found")


def select_llm(profiles, running):
    candidates = [profile.container for profile in profiles if profile.container in running]
    if len(candidates) != 1:
        raise RuntimeError("Expected exactly one running registered LLM container, found %d" % len(candidates))
    return candidates[0]


def run(*args):
    return subprocess.check_output(args, text=True, timeout=50).strip()


def docker(*args):
    return run("docker", *args)


def inspect(name):
    return json.loads(docker("inspect", "--type", "container", name))[0]


def present(name):
    return name in docker("ps", "-a", "--format", "{{.Names}}").splitlines()


def ready(profile):
    for _ in range(70):
        try:
            with urllib.request.urlopen(URL + "/capabilities", timeout=2) as response:
                caps = json.load(response)
            if (caps.get("backend") == "comfyui") == (profile == "comfy"):
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise RuntimeError("Image API did not become ready")


def ensure_drained():
    pid = run("systemctl", "--user", "show", "dgx-sandbox.service", "-p", "MainPID", "--value")
    environ = Path("/proc", pid, "environ").read_bytes().split(b"\0")
    whole = dict(item.decode().split("=", 1) for item in environ
                 if item.startswith(b"DGX_SANDBOX_SHARED_DIR="))
    shared = whole.get("DGX_SANDBOX_SHARED_DIR")
    lease = str(Path(shared).expanduser() / "image-service.json") if shared else None
    if not lease:
        return
    lease = Path(lease)
    if not lease.exists():
        return
    state = json.loads(lease.read_text())
    if state.get("uncertain"):
        raise RuntimeError("Image service has an unresolved job lease")
    stale = []
    for job in state.get("jobs", []):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", job):
            raise RuntimeError("Invalid job id in the lease file")
        try:
            with urllib.request.urlopen(URL + "/jobs/" + job, timeout=4) as response:
                status = json.load(response).get("status")
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            stale.append(job)
            continue
        if status not in {"completed", "failed", "cancelled"}:
            raise RuntimeError("Wait for the current image jobs to finish")
        raise RuntimeError("Wait for the clients to finish polling the image jobs")
    return stale


def register_expired_jobs(ids):
    for job_id in ids:
        if not job_id.startswith("job_"):
            raise RuntimeError("Unrecognized job id in the lease file")
        job = {"id": job_id, "status": "failed", "updated": time.time(), "step": 0,
               "error": {"message": "Previous image job expired"}}
        (ROOT / "state" / (job_id + ".json")).write_text(json.dumps(job), encoding="utf-8")


def create():
    name = PROFILES["comfy"]
    if present(name):
        return
    (ROOT / "state").mkdir(exist_ok=True)
    docker("create", "--pull", "never", "--init", "--gpus", "all", "--restart", "unless-stopped",
           "--name", name, "--label", "dgx.image.backend=comfy", "-p", "8010:8010",
           "-v", f"{MODELS}:/opt/ComfyUI/models:ro", "-v", f"{ROOT}/state:/state",
           "-v", f"{ROOT}/image_api.py:/opt/dgx/image_api.py:ro",
           "--entrypoint", "python3", "dgx-comfyui-qwenimage21:v0.45.0", "/opt/dgx/image_api.py")


def switch(target):
    control = load_model_control()
    llm = select_llm(control.PROFILES.values(), control.running_containers())
    before = inspect(llm)["State"]
    current = inspect(ACTIVE)
    source = (current["Config"].get("Labels") or {}).get("dgx.image.backend", "q8")
    if source == target:
        if not current["State"]["Running"]:
            docker("start", ACTIVE)
        ready(target)
        return
    if target == "comfy":
        if not before["Running"]:
            raise RuntimeError("Working LLM profile must be running")
        with open("/proc/meminfo") as handle:
            available = next(int(line.split()[1]) for line in handle if line.startswith("MemAvailable:"))
        if available < 8 * 2 ** 20:
            raise RuntimeError("Insufficient available memory before image backend switch")
        create()
    if not present(PROFILES[target]) or present(PROFILES[source]):
        raise RuntimeError("Image profile containers are not in the expected state")
    expired = ensure_drained()
    if target == "comfy" and expired:
        register_expired_jobs(expired)
    if current["State"]["Running"]:
        docker("stop", "--time", "15", ACTIVE)
    saved = activated = False
    try:
        docker("rename", ACTIVE, PROFILES[source])
        saved = True
        docker("rename", PROFILES[target], ACTIVE)
        activated = True
        docker("start", ACTIVE)
        ready(target)
        # Проверка внутри try: если LLM изменилась за время переключения, откат восстанавливает прежний профиль
        after = inspect(llm)["State"]
        for field in ("Running", "StartedAt", "Pid"):
            if before[field] != after[field]:
                raise RuntimeError("LLM state changed during image backend switch")
    except Exception:
        if activated:
            with contextlib.suppress(Exception):
                docker("stop", "--time", "10", ACTIVE)
            docker("rename", ACTIVE, PROFILES[target])
        if saved:
            docker("rename", PROFILES[source], ACTIVE)
        if current["State"]["Running"]:
            docker("start", ACTIVE)
            ready(source)
        raise
    print(f"Image backend {target} ready, LLM {llm} PID {after['Pid']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=PROFILES)
    args = parser.parse_args()
    with LOCK.open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        switch(args.profile)


if __name__ == "__main__":
    main()
