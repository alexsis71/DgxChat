"""Create (without starting) an NVFP4 Mistral container using the pinned local Spark image."""
import json
import fcntl
from pathlib import Path
import subprocess

MODEL = 'Mistral-Small-4-119B-2603-NVFP4'
NAME = 'mistral-small4-nvfp4'
EAGER_NAME = 'mistral-small4-nvfp4-eager'
GRAPH_CONFIG = {'mode': 0, 'cudagraph_mode': 'FULL_DECODE_ONLY', 'cudagraph_capture_sizes': [1, 2, 4, 8]}


def docker(*args):
    return subprocess.check_output(['docker', *args], text=True).strip()


def main():
    home = Path.home()
    bundle = home / 'model-switch'
    bundle.mkdir(exist_ok=True)
    qwen = json.loads(docker('inspect', 'qwen38-fp4local'))[0]
    if '--port' not in qwen['Config']['Cmd'][-1] or qwen['Config']['Env'].count('PORT=8002') != 1:
        raise SystemExit('Expected the existing Qwen container on port 8002')
    backup = bundle / 'qwen-container-before-mistral.json'
    if not backup.exists():
        backup.write_text(json.dumps(qwen, indent=2))
        backup.chmod(0o600)
    base_image = qwen['Image']
    tag = 'dgx-mistral-small4:20261107'
    existing = subprocess.run(['docker', 'image', 'inspect', tag], capture_output=True, text=True)
    if existing.returncode == 0 and json.loads(existing.stdout)[0]['Id'] != base_image:
        raise SystemExit('Refusing to replace a different existing Mistral image tag')
    docker('tag', base_image, tag)
    runtime = json.loads(docker('image', 'inspect', 'dgx-mistral-small4:20261107-tf5161'))[0]
    base_layers = json.loads(docker('image', 'inspect', base_image))[0]['RootFS']['Layers']
    if runtime['RootFS']['Layers'][:len(base_layers)] != base_layers:
        raise SystemExit('Mistral compatibility image must be derived from the existing Spark image')
    image = runtime['Id']
    model_dir = home / 'models' / MODEL
    model_dir.mkdir(parents=True, exist_ok=True)
    cache = bundle / 'mistral-cache'
    cache.mkdir(exist_ok=True)
    args = ['serve', '/model', '--served-model-name', 'mistral-small-4', 'qwen3.8-flash-next',
            '--host', '0.0.0.0', '--port', '8002', '--tensor-parallel-size', '1',
            '--tokenizer-mode', 'mistral', '--config-format', 'mistral', '--load-format', 'mistral',
            '--dtype', 'bfloat16', '--quantization', 'compressed-tensors',
            '--attention-backend', 'TRITON_MLA', '--moe-backend', 'b12x', '--linear-backend', 'b12x',
            '--tool-call-parser', 'mistral', '--enable-auto-tool-choice', '--reasoning-parser', 'mistral',
            '--max-model-len', '262144', '--max-num-seqs', '2', '--max-num-batched-tokens', '4096',
            '--kv-cache-memory-bytes', str(8 * 1024**3), '--gpu-memory-utilization', '0.72',
            '--middleware', 'dgx_mistral_compat.ReasoningCompatibility',
            '--enable-chunked-prefill', '--enable-prefix-caching']
    eager_args = args + ['--enforce-eager']
    args += ['--compilation-config', json.dumps(GRAPH_CONFIG)]
    for name, profile_args in [(NAME, args), (EAGER_NAME, eager_args)]:
        found = subprocess.run(['docker', 'inspect', name], capture_output=True, text=True)
        if found.returncode == 0:
            current = json.loads(found.stdout)[0]
            if current['Image'] != image or current['Config']['Cmd'] != profile_args:
                raise SystemExit('Existing Mistral container differs; inspect it before replacing it: ' + name)
            continue
        docker('create', '--name', name, '--restart', 'no', '--gpus', 'all', '--ipc', 'host', '--network', 'host',
               '--shm-size', '16g', '--ulimit', 'memlock=-1', '--ulimit', 'stack=67108864',
               '--security-opt', 'seccomp=unconfined', '--security-opt', 'apparmor=unconfined',
               '-e', 'HF_HUB_OFFLINE=1', '-e', 'TRANSFORMERS_OFFLINE=1', '-e', 'CUTE_DSL_ARCH=sm_121a',
               '-e', 'VLLM_WORKER_MULTIPROC_METHOD=spawn', '-e', 'VLLM_B12X_MOE_FP4_FORCE_A16=1',
               '-e', 'B12X_W4A16_A4_PREFILL=1', '-e', 'VLLM_ENGINE_READY_TIMEOUT_S=1800',
               '-e', 'PYTHONPATH=/opt/dgx', '-v', str(bundle / 'dgx_mistral_compat.py') + ':/opt/dgx/dgx_mistral_compat.py:ro',
               '-v', str(model_dir) + ':/model:ro', '-v', str(cache) + ':/root/.cache',
               '--entrypoint', 'vllm', image, *profile_args)
    profiles = {'qwen': {'container': 'qwen38-fp4local', 'model': 'qwen3.8-flash-next', 'min_available_gib': 86},
                'mistral': {'container': NAME, 'model': 'mistral-small-4', 'min_available_gib': 82,
                            'family': 'mistral', 'execution': 'cuda-graphs', 'max_model_len': 262144,
                            'directory': str(model_dir), 'revision': '45331841b631f4e281df8e959ea3cc9beb84298a'}}
    profiles['mistral-eager'] = dict(profiles['mistral'], container=EAGER_NAME, execution='eager')
    (bundle / 'profiles.json').write_text(json.dumps(profiles, indent=2))
    (bundle / 'mistral-container-spec.json').write_text(json.dumps({'image': image, 'base_image': base_image, 'args': args}, indent=2))
    print(json.dumps({'container': NAME, 'state': json.loads(docker('inspect', NAME))[0]['State']['Status'],
                      'port': 8002, 'image': image, 'profiles': str(bundle / 'profiles.json')}))


if __name__ == '__main__':
    bundle = Path.home() / 'model-switch'
    bundle.mkdir(exist_ok=True)
    with (bundle / 'switch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main()
