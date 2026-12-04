"""Internal DgxChat ASR HTTP adapter for lecture-pipeline's GigaAM recognizer."""

import logging
import os
from pathlib import Path
import tempfile
import threading

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
import torch

from lecture_pipeline.asr_client import ASRClient, ASRError, is_audio
from lecture_pipeline.config import ASRSettings


MODEL = Path("/models/gigaam")
MAX_UPLOAD = 16 * 1024 * 1024
log = logging.getLogger("dgxchat.asr")
app = FastAPI()
working = threading.Lock()
recognizer = ASRClient(ASRSettings(
    backend="gigaam", gigaam_model_dir=str(MODEL), model="GigaAM-v3 e2e_rnnt",
    device="cuda:0", compute_type="float32", language="ru", chunk_minutes=10,
))


def require_cuda():
    if not torch.cuda.is_available():
        raise HTTPException(503, "GigaAM требует доступную CUDA GPU.")


@app.get("/health")
def health():
    require_cuda()
    if not all(os.access(MODEL / name, os.R_OK) for name in ("config.json", "pytorch_model.bin", "tokenizer.model")):
        raise HTTPException(503, "Файлы GigaAM недоступны.")
    return {"status": "ok", "engine": "gigaam", "device": "cuda:0",
            "gpu": torch.cuda.get_device_name(0), "weights_loaded": torch.cuda.memory_allocated(0) > 0}


@app.post("/v1/transcribe")
def transcribe(file: UploadFile = File(...), language: str = Form("")):
    require_cuda()
    if language.strip().lower() not in ("", "ru"):
        raise HTTPException(400, "Этот профиль GigaAM поддерживает русский язык. Используйте ru или оставьте язык пустым.")
    name = file.filename or ""
    if not is_audio(Path(name)):
        raise HTTPException(400, "Неподдерживаемое расширение аудио или видео.")
    if not working.acquire(blocking=False):
        raise HTTPException(409, "Уже идёт распознавание.")
    try:
        with tempfile.TemporaryDirectory(prefix="dgxchat-asr-") as directory:
            path = Path(directory) / ("input" + Path(name).suffix.lower())
            total = 0
            with path.open("wb") as target:
                while block := file.file.read(1024 * 1024):
                    total += len(block)
                    if total > MAX_UPLOAD:
                        raise HTTPException(413, "Аудиофайл больше 16 МиБ.")
                    target.write(block)
            if not total:
                raise HTTPException(400, "Пустой аудиофайл.")
            torch.cuda.reset_peak_memory_stats(0)
            try:
                result = recognizer.transcribe(path)
            except ASRError as exc:
                log.warning("GigaAM transcription failed: %s", exc)
                raise HTTPException(422, "GigaAM не удалось распознать аудиодорожку.") from exc
            return {"text": result.text, "segments": result.segments,
                    "duration_s": result.duration_s, "language": result.language or "ru",
                    "engine": "gigaam", "device": "cuda:0",
                    "peak_cuda_allocated_bytes": torch.cuda.max_memory_allocated(0)}
    finally:
        working.release()
