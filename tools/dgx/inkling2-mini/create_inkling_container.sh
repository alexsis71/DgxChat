#!/bin/bash
# Создание контейнера inkling2-mini-uncensored-nvfp4 (vLLM day-0 inkling2_loop, DGX Spark).
# Веса: ~/models/Inkling-2-Mini-UNCENSORED-NVFP4 (dealignai, revision 53730988b868970243032f1a8ba8e45de297ffc4).
# Контейнер создаётся остановленным; запуск — llama-swap через lifecycle.py start inkling.
set -e
NAME=inkling2-mini-uncensored-nvfp4
IMAGE=vllm/vllm-openai:inkling-2-mini
mkdir -p "$HOME/inkling2-mini-test/cache/vllm" "$HOME/inkling2-mini-test/cache/flashinfer" "$HOME/inkling2-mini-test/cache/triton"
if docker container inspect "$NAME" >/dev/null 2>&1; then
  echo "контейнер $NAME уже существует" >&2
  exit 1
fi
docker create --name "$NAME" \
  --restart no --gpus all --ipc host --network host --shm-size=16g \
  --ulimit memlock=-1 --ulimit stack=67108864 \
  --security-opt seccomp=unconfined --security-opt apparmor=unconfined \
  -e HF_HUB_OFFLINE=1 \
  -v "$HOME/models/Inkling-2-Mini-UNCENSORED-NVFP4:/models/inkling:ro" \
  -v "$HOME/inkling2-mini-test/cache/vllm:/root/.cache/vllm" \
  -v "$HOME/inkling2-mini-test/cache/flashinfer:/root/.cache/flashinfer" \
  -v "$HOME/inkling2-mini-test/cache/triton:/root/.triton" \
  "$IMAGE" \
  /models/inkling \
  --served-model-name inkling-2-mini-uncensored-nvfp4 \
  --host 127.0.0.1 --port 18046 \
  --tensor-parallel-size 1 \
  --max-model-len 262144 \
  --gpu-memory-utilization 0.72 \
  --reasoning-parser inkling \
  --enable-auto-tool-choice --tool-call-parser inkling \
  --speculative-config '{"method":"dspark","num_speculative_tokens":7,"draft_sample_method":"probabilistic"}'
echo "контейнер $NAME создан (остановлен), порт 18046"
