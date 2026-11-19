"""Serve the DgxChat image API using a fixed Qwen-Image-2.1-Turbo workflow."""

import asyncio
import base64
import binascii
from contextlib import suppress
import io
import json
import logging
from pathlib import Path
import re
import secrets
import signal
import time
import uuid

from aiohttp import ClientError, ClientSession, ClientTimeout, web, WSMsgType
from PIL import Image, ImageOps, UnidentifiedImageError


NAME = "Qwen-Image-2.1-Turbo-NVFP4"
UNET = "qwen_image_2.1_turbo_nvfp4_BdB_SR.safetensors"
ENCODER = "qwen3vl_8b_turbo_nvfp4.safetensors"
VAE = "qwen_image_2.1_vae_bf16.safetensors"
SIGMAS = "1.0, 0.978453, 0.95418, 0.926626, 0.89508, 0.845148, 0.704534, 0.414568, 0.0"
MAX_SIDE = 1536
MAX_PIXELS = 1024 * 1536
MAX_BODY = 32 * 1024 * 1024
MAX_REF_PIXELS = 16 * 1024 * 1024
QUEUE_SIZE = 8
RETENTION = 3600
TIMEOUT = 600
FINISHED = {"completed", "cancelled", "failed"}
COMFY = "http://127.0.0.1:8188"
INPUT = Path("/opt/ComfyUI/input")
DATA = Path("/state")
CAPS = {
    "backend": "comfyui",
    "model": {"name": NAME, "stem": NAME},
    "current_mode": "img_gen",
    "supported_modes": ["img_gen"],
    "limits": {"min_width": 64, "min_height": 64, "max_width": MAX_SIDE, "max_height": MAX_SIDE,
               "max_pixels": MAX_PIXELS, "max_batch_count": 1, "max_queue_size": QUEUE_SIZE},
    "defaults": {"width": 512, "height": 512, "sample_params": {
        "sample_steps": 8, "sample_method": "euler", "guidance": {"txt_cfg": 1.0}}},
    "output_formats": ["png", "jpeg"],
    "output_formats_by_mode": {"img_gen": ["png", "jpeg"]},
    "preview_modes": ["none"],
    "features": {"ref_images": True, "cancel_queued": True, "cancel_generating": True, "preview": False},
}


def graph(options, reference, prefix):
    def node(kind, **inputs):
        return {"class_type": kind, "inputs": inputs}

    def ref(number, result=0):
        return [str(number), result]

    w, h = options["width"], options["height"]
    encode = {"clip": ref(2), "prompt": options["prompt"], "negative_prompt": "",
              "resolution": 0 if reference else 1024}
    if reference:
        encode.update({"images.image_1": ref(21), "vae": ref(3)})
    result = {
        "1": node("UNETLoader", unet_name=UNET, weight_dtype="default"),
        "2": node("CLIPLoader", clip_name=ENCODER, type="qwen_image", device="default"),
        "3": node("VAELoader", vae_name=VAE),
        "4": node("TextEncodeQwenImage21", **encode),
        "6": node("SamplerCustomAdvanced", noise=ref(9), guider=ref(10), sampler=ref(11),
                  sigmas=ref(12), latent_image=ref(4, 2) if reference else ref(5)),
        "7": node("VAEDecode", samples=ref(6), vae=ref(3)),
        "8": node("SaveImage", images=ref(7), filename_prefix=prefix),
        "9": node("RandomNoise", noise_seed=options["seed"]),
        "10": node("BasicGuider", model=ref(1), conditioning=ref(4)),
        "11": node("KSamplerSelect", sampler_name="euler"),
        "12": node("ManualSigmas", sigmas=SIGMAS),
    }
    if reference:
        result["21"] = node("LoadImage", image=reference)
    else:
        result["5"] = node("EmptyLatentImage", width=w, height=h, batch_size=1)
    return result


def parse(body):
    if not isinstance(body, dict):
        raise ValueError("Expected a JSON object")
    prompt = body.get("prompt")
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 16000:
        raise ValueError("Prompt must contain 1–16000 characters")
    block = re.search(r"\s*<sd_cpp_extra_args>(.*?)</sd_cpp_extra_args>\s*$", prompt, re.S)
    seed = body.get("seed", -1)
    if block:
        extra = json.loads(block[1])
        if not isinstance(extra, dict) or set(extra) - {"seed"}:
            raise ValueError("Only seed is supported in sd_cpp_extra_args")
        seed = extra.get("seed", seed)
        prompt = prompt[:block.start()].strip()
        if not prompt:
            raise ValueError("Missing prompt text")
    if type(seed) is not int or not -1 <= seed < 2 ** 64:
        raise ValueError("Invalid seed")
    if seed == -1:
        seed = secrets.randbits(63)
    if body.get("batch_count", 1) != 1:
        raise ValueError("Only one output per request is supported")
    if any(body.get(key) for key in ("mask", "mask_image", "sample_params", "negative_prompt")):
        raise ValueError("Turbo uses a fixed eight-step workflow")
    fmt = body.get("output_format", "png")
    if fmt not in ("png", "jpeg"):
        raise ValueError("Expected png or jpeg output")
    quality = body.get("output_compression", 85)
    if type(quality) is not int or not 0 <= quality <= 100:
        raise ValueError("Invalid output_compression")
    refs = body.get("ref_images", [])
    if not isinstance(refs, list) or len(refs) > 1:
        raise ValueError("Only one reference image is supported")
    reference = None
    try:
        if refs:
            value = refs[0]
            if not isinstance(value, str):
                raise ValueError("Invalid reference")
            if value.startswith(("data:image/png;base64,", "data:image/jpeg;base64,")):
                value = value.split(",", 1)[1]
            raw = base64.b64decode(value, validate=True)
            with Image.open(io.BytesIO(raw), formats=("PNG", "JPEG")) as source:
                if source.width * source.height > MAX_REF_PIXELS:
                    raise ValueError("Reference is too large")
                reference = ImageOps.exif_transpose(source).convert("RGB")
    except (binascii.Error, OSError, Image.DecompressionBombError) as exc:
        raise ValueError("Invalid PNG or JPEG reference") from exc
    dims = reference.size if reference else (512, 512)
    w, h = (body.get(key, max(64, round(dim / 32) * 32)) for key, dim in zip(("width", "height"), dims))
    if (any(type(dim) is not int or dim % 32 or not 64 <= dim <= MAX_SIDE for dim in (w, h))
            or w * h > MAX_PIXELS):
        raise ValueError("Sides must be multiples of 32, between 64 and 1536, with at most 1572864 pixels")
    return {"prompt": prompt, "width": w, "height": h, "seed": seed,
            "format": fmt, "quality": quality}, reference


def available_kib():
    with open("/proc/meminfo") as source:
        for line in source:
            if line.startswith("MemAvailable:"):
                return int(line.split()[1])
    raise RuntimeError("MemAvailable missing")


def minimum_available_gib(options, reference):
    pixels = options["width"] * options["height"]
    return (8 if reference else 6) + max(0, pixels - 1024 ** 2) / 2 ** 18


class Backend:
    def __init__(self, http):
        self.http = http
        self.jobs = {}
        self.queue = asyncio.Queue(QUEUE_SIZE)
        self.running = None
        self.cancel_event = None
        self.worker = asyncio.create_task(self.work())

    def save(self, job):
        path = DATA / (job["id"] + ".json")
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(job), encoding="utf-8")
        tmp.replace(path)

    def recover(self):
        for path in DATA.glob("job_*.json"):
            job = json.loads(path.read_text(encoding="utf-8"))
            if job["status"] not in FINISHED:
                self.finish(job, "failed", "Image service restarted")
            self.jobs[job["id"]] = job
        self.prune()

    def prune(self):
        terminal = sorted((job for job in self.jobs.values() if job["status"] in FINISHED),
                          key=lambda job: job["updated"], reverse=True)
        for index, job in enumerate(terminal):
            if index < 64 and time.time() - job["updated"] < RETENTION:
                continue
            for extension in (".json", ".image"):
                (DATA / (job["id"] + extension)).unlink(missing_ok=True)
            self.jobs.pop(job["id"], None)

    def submit(self, opts, reference):
        self.prune()
        if self.queue.full():
            raise web.HTTPServiceUnavailable(text="Image queue is full")
        if available_kib() < minimum_available_gib(opts, reference is not None) * 2 ** 20:
            raise web.HTTPServiceUnavailable(text="Insufficient available memory on DGX")
        token = "job_" + uuid.uuid4().hex
        job = {"id": token, "status": "queued", "updated": time.time(), "step": 0}
        filename = token + ".png" if reference is not None else None
        if filename:
            ImageOps.fit(reference, (opts["width"], opts["height"])).save(INPUT / filename)
        self.save(job)
        self.jobs[token] = job
        self.queue.put_nowait((job, opts, filename))
        return job

    def finish(self, job, status, error=None):
        if error:
            job["error"] = {"message": error}
        job.update(status=status, updated=time.time())
        self.save(job)

    def info(self, job):
        details = {"id": job["id"], "status": job["status"]}
        if job["status"] == "generating":
            details["preview"] = {"step": job["step"], "total_steps": 8}
        if job["status"] == "completed":
            raw = (DATA / (job["id"] + ".image")).read_bytes()
            details["result"] = {"images": [{"b64_json": base64.b64encode(raw).decode("ascii")}]}
        if "error" in job:
            details["error"] = job["error"]
        return details

    async def call(self, path, data=None, params=None, *, binary=False):
        async with self.http.request("POST" if data is not None else "GET", COMFY + path,
                                     json=data, params=params) as response:
            response.raise_for_status()
            if binary:
                return await response.read()
            if response.content_type == "application/json":
                return await response.json()
            return None

    async def progress(self, ws, job, prompt_id):
        async for event in ws:
            if event.type == WSMsgType.TEXT:
                update = event.json()
                data = update.get("data") or {}
                if (update.get("type") == "progress" and data.get("prompt_id") == prompt_id
                        and str(data.get("node")) == "6"):
                    job["step"] = min(8, int(data["value"]))

    async def run(self, job, opts, filename):
        if available_kib() < minimum_available_gib(opts, filename is not None) * 2 ** 20:
            raise RuntimeError("Insufficient available memory on DGX")
        async with self.http.ws_connect(COMFY + "/ws", params={"clientId": job["id"]}) as ws:
            payload = {"prompt": graph(opts, filename, job["id"]), "client_id": job["id"]}
            prompt_id = (await self.call("/prompt", payload))["prompt_id"]
            self.finish(job, "generating")
            progress = asyncio.create_task(self.progress(ws, job, prompt_id))
            interrupted = None
            started = time.monotonic()
            try:
                while True:
                    response = await self.call("/history/" + prompt_id)
                    result = response.get(prompt_id)
                    if result is not None:
                        if interrupted:
                            self.finish(job, "cancelled" if interrupted == "user" else "failed",
                                        None if interrupted == "user" else interrupted)
                            return
                        if result["status"]["status_str"] != "success":
                            for event_type, data in result["status"].get("messages", []):
                                if event_type == "execution_error":
                                    raise RuntimeError(str(data.get("exception_message") or "Workflow failed")[:320])
                            raise RuntimeError("ComfyUI workflow failed")
                        image, = result["outputs"]["8"]["images"]
                        view = {key: image[key] for key in ("filename", "subfolder", "type")}
                        raw = await self.call("/view", params=view, binary=True)
                        with Image.open(io.BytesIO(raw)) as output:
                            if output.size != (opts["width"], opts["height"]):
                                raise RuntimeError("ComfyUI returned an unexpected output size")
                            if opts["format"] == "jpeg":
                                converted = io.BytesIO()
                                output.convert("RGB").save(converted, format="JPEG", quality=opts["quality"])
                                raw = converted.getvalue()
                        (DATA / (job["id"] + ".image")).write_bytes(raw)
                        self.finish(job, "completed")
                        return
                    if not interrupted:
                        if self.cancel_event.is_set():
                            interrupted = "user"
                        elif available_kib() < int(3.5 * 2 ** 20):
                            interrupted = "Image generation paused to protect DGX memory"
                        elif time.monotonic() - started > TIMEOUT:
                            interrupted = "Image generation timed out"
                        if interrupted:
                            await self.call("/queue", {"delete": [prompt_id]})
                            await self.call("/interrupt", {"prompt_id": prompt_id})
                            started = time.monotonic()
                    elif time.monotonic() - started > 45:
                        raise RuntimeError("ComfyUI did not acknowledge interruption")
                    if interrupted:
                        queue = await self.call("/queue")
                        active = queue["queue_running"] + queue["queue_pending"]
                        if not any(item[1] == prompt_id for item in active):
                            self.finish(job, "cancelled" if interrupted == "user" else "failed",
                                        None if interrupted == "user" else interrupted)
                            return
                    await asyncio.sleep(0.35)
            finally:
                progress.cancel()
                with suppress(asyncio.CancelledError, ClientError):
                    await progress

    async def work(self):
        while True:
            job, opts, filename = await self.queue.get()
            self.running = job["id"]
            self.cancel_event = asyncio.Event()
            try:
                if job["status"] == "queued":
                    await self.run(job, opts, filename)
            except Exception as exc:
                logging.exception("Image job %s failed", job["id"])
                self.finish(job, "failed", str(exc)[:320])
            finally:
                if filename:
                    (INPUT / filename).unlink(missing_ok=True)
                for image in OUTPUT.glob(job["id"] + "_*.png"):
                    image.unlink(missing_ok=True)
                self.running = None
                self.queue.task_done()

    def cancel(self, job):
        if job["status"] == "queued" and job["id"] != self.running:
            self.finish(job, "cancelled")
        elif job["id"] == self.running and job["status"] not in FINISHED:
            self.cancel_event.set()
        return self.info(job)


OUTPUT = Path("/opt/ComfyUI/output")


def find_job(request, backend):
    job = backend.jobs.get(request.match_info["id"])
    if job is None:
        # A stale lease can outlive a backend cutover or restart.
        raise web.HTTPNotFound(text="Unknown image job")
    return job


async def openai_body(request):
    if request.content_type == "multipart/form-data":
        body = {}
        files = []
        async for part in await request.multipart():
            raw = bytearray()
            while chunk := await part.read_chunk():
                raw.extend(chunk)
                if request["body_size"] + len(raw) > MAX_BODY:
                    raise web.HTTPRequestEntityTooLarge(
                        max_size=MAX_BODY, actual_size=request["body_size"] + len(raw)
                    )
            if request["body_size"] + len(raw) > MAX_BODY:
                raise web.HTTPRequestEntityTooLarge(max_size=MAX_BODY, actual_size=request["body_size"] + len(raw))
            request["body_size"] += len(raw)
            if part.name in ("image", "image[]"):
                files.append(base64.b64encode(raw).decode("ascii"))
            elif part.filename:
                raise ValueError("Unsupported edit attachment")
            else:
                body[part.name] = raw.decode("utf-8")
    else:
        body = await request.json()
        files = body.get("image") if request.path.endswith("/edits") else []
        files = [files] if isinstance(files, str) else files
    result = {key: body[key] for key in ("prompt", "output_format") if key in body}
    if request.path.endswith("/edits"):
        if not files:
            raise ValueError("A reference image is required")
        result["ref_images"] = files
    if body.get("response_format", "b64_json") != "b64_json":
        raise ValueError("Only b64_json responses are supported")
    if "size" in body and body["size"] != "auto":
        match = re.fullmatch(r"(\d+)x(\d+)", str(body["size"]))
        if not match:
            raise ValueError("Invalid image size")
        result["width"], result["height"] = map(int, match.groups())
    for target, source in (("batch_count", "n"), ("output_compression", "output_compression"), ("seed", "seed")):
        if source in body:
            result[target] = int(body[source])
    return result


async def serve(backend):
    app = web.Application(client_max_size=MAX_BODY)

    async def caps(request):
        return web.json_response(CAPS)

    async def models(request):
        return web.json_response({"object": "list", "data": [{"id": NAME, "object": "model"}]})

    async def job_route(request):
        job = find_job(request, backend)
        return web.json_response(backend.cancel(job) if request.method == "POST" else backend.info(job))

    async def submit(request):
        synchronous = request.path.startswith("/v1/")
        try:
            request["body_size"] = 0
            body = await openai_body(request) if synchronous else await request.json()
            options, reference = parse(body)
        except (AttributeError, ValueError, TypeError, UnidentifiedImageError) as exc:
            raise web.HTTPBadRequest(text=str(exc)) from exc
        job = backend.submit(options, reference)
        if not synchronous:
            return web.json_response({"id": job["id"], "status": "queued"})
        while job["status"] not in FINISHED:
            await asyncio.sleep(0.35)
        if job["status"] != "completed":
            raise web.HTTPBadGateway(text=job.get("error", {}).get("message", job["status"]))
        return web.json_response({"created": int(job["updated"]), "data": backend.info(job)["result"]["images"]})

    app.add_routes([web.get("/sdcpp/v1/capabilities", caps), web.get("/v1/models", models),
                    web.post("/sdcpp/v1/img_gen", submit), web.get("/sdcpp/v1/jobs/{id}", job_route),
                    web.post("/sdcpp/v1/jobs/{id}/cancel", job_route),
                    web.post("/v1/images/generations", submit), web.post("/v1/images/edits", submit)])
    runner = web.AppRunner(app, shutdown_timeout=3)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", 8010).start()
    return runner


async def main():
    shutdown = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(sig, shutdown.set)
    DATA.mkdir(exist_ok=True)
    for file in INPUT.glob("job_*.png"):
        file.unlink()
    comfy = await asyncio.create_subprocess_exec(
        "python3", "main.py", "--listen", "127.0.0.1", "--disable-all-custom-nodes",
        "--lowvram", "--reserve-vram", "5", "--preview-method", "none",
    )
    process = asyncio.create_task(comfy.wait())
    stopping = asyncio.create_task(shutdown.wait())
    try:
        async with ClientSession(timeout=ClientTimeout(total=10)) as http:
            backend = Backend(http)
            backend.recover()
            for _ in range(100):
                if process.done() or stopping.done():
                    raise RuntimeError("ComfyUI stopped during startup")
                try:
                    await backend.call("/system_stats")
                    break
                except (ClientError, asyncio.TimeoutError):
                    await asyncio.sleep(0.5)
            else:
                raise RuntimeError("ComfyUI API did not start")
            runner = await serve(backend)
            try:
                await asyncio.wait((process, stopping), return_when=asyncio.FIRST_COMPLETED)
                if process.done() and not stopping.done():
                    raise RuntimeError(f"ComfyUI exited with {comfy.returncode}")
            finally:
                backend.worker.cancel()
                with suppress(asyncio.CancelledError):
                    await backend.worker
                await runner.cleanup()
    finally:
        if comfy.returncode is None:
            comfy.terminate()
            try:
                await asyncio.wait_for(asyncio.shield(process), 5)
            except asyncio.TimeoutError:
                comfy.kill()
                await process


if __name__ == "__main__":
    asyncio.run(main())
