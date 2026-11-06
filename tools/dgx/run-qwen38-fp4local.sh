#!/bin/bash
# Запуск nvidia/Qwen3.8-Flash-Next-FP4-Local рядом с sd-server на DGX Spark (эксперимент 2026-10-20).
# Контейнер сообщества eugr/spark-vllm-b12x, порт 8004; параметры памяти — как у работающего qwen38-flash-v030
# (утилизация 0,72, 8 последовательностей), чтобы осталось место для qwen-image-sd (~17 ГБ).
# Контекст 262144 — штатный предел модели; с 2026-11-02 включён и на основном endpoint 8002.
# Остановка: docker rm -f qwen38-fp4local
# Контейнер с --network host: ufw закрывает его порт, нужно правило (см. docs/OPERATIONS.md, строка «Файрвол»),
# иначе NAS и клиенты по LAN получают таймаут (в приложении 502).
set -e
PORT=${PORT:-8004}
UTIL=${UTIL:-0.72}
CTX=${CTX:-262144}
NAME=${NAME:-qwen38-fp4local}
# имя модели в API (для замены flash-next на порту 8002: SERVED=qwen3.8-flash-next PORT=8002)
SERVED=${SERVED:-qwen3.8-flash-next-fp4local}
RESTART=${RESTART:-no}
mkdir -p "$HOME/.cache/vllm" "$HOME/.cache/flashinfer" "$HOME/.triton" "$HOME/.cache/b12x"

docker rm -f "$NAME" >/dev/null 2>&1 || true
docker run -d --name "$NAME" \
  --restart "$RESTART" --gpus all --ipc host --network host --shm-size=16g \
  --ulimit memlock=-1 --ulimit stack=67108864 \
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
  -e HF_HUB_OFFLINE=1 \
  -e PORT="$PORT" -e SERVED="$SERVED" -e UTIL="$UTIL" -e CTX="$CTX" \
  -v "$HOME/models/huggingface:/root/.cache/huggingface" \
  -v "$HOME/.cache/vllm:/root/.cache/vllm" \
  -v "$HOME/.cache/flashinfer:/root/.cache/flashinfer" \
  -v "$HOME/.triton:/root/.triton" \
  -v "$HOME/.cache/b12x:/root/.cache/b12x" \
  --entrypoint /bin/bash \
  eugr/spark-vllm-b12x:latest -c '
export VLLM_PLE_TABLE_MEMORY="disk"
export B12X_DISK_BACKEND="io_uring"
export CUTE_DSL_ARCH="sm_121a"
export SAFETENSORS_FAST_GPU="1"
export VLLM_WORKER_MULTIPROC_METHOD="spawn"
export VLLM_SSM_CONV_STATE_LAYOUT="DS"
export VLLM_USE_AOT_COMPILE="1"
export VLLM_USE_MEGA_AOT_ARTIFACT="1"
export VLLM_USE_V2_MODEL_RUNNER="1"
export B12X_POLICY_MODE="auto"
export VLLM_MXFP8_LM_HEAD="1"
export VLLM_B12X_MOE_FP4_LAYER_MAX_INPUT_SCALE="w13"
export VLLM_B12X_MOE_FP4_FORCE_A16=1
export B12X_W4A16_A4_PREFILL=1
export VLLM_ENGINE_READY_TIMEOUT_S=1800
exec vllm serve nvidia/Qwen3.8-Flash-Next-FP4-Local \
    --served-model-name "$SERVED" \
    --host 0.0.0.0 --port "$PORT" \
    --tensor-parallel-size 1 --pipeline-parallel-size 1 \
    --mamba-cache-mode align \
    --enable-prefix-caching --enable-chunked-prefill \
    --dtype bfloat16 --kv-cache-dtype fp8 \
    --quantization modelopt_mixed \
    --block-size 16 --load-format b12x \
    --max-model-len "$CTX" --max-num-seqs 8 --max-num-batched-tokens 4096 \
    --speculative-config "{\"method\":\"mtp\",\"num_speculative_tokens\":4}" \
    --gdn-decode-kernel b12x --linear-backend b12x --moe-backend b12x \
    --no-enable-flashinfer-autotune \
    --mm-encoder-tp-mode data \
    --reasoning-parser qwen3 --tool-call-parser qwen3_xml --enable-auto-tool-choice \
    --compilation-config "{\"pass_config\":{\"fuse_act_quant\":true}}" \
    --gpu-memory-utilization "$UTIL"
'
echo "контейнер $NAME запущен, порт $PORT"
