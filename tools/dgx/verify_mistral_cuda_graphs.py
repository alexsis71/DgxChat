"""Verify the deployed CUDA Graphs profile, preserved eager rollback, SSE and tools."""
import json
import fcntl
from pathlib import Path
import statistics
import subprocess

import benchmark_mistral_spec as bench
import model_switch as switch
import prepare_mistral_small4 as prepare


def main():
    deployment = json.loads((switch.BUNDLE / 'cuda-graphs-deployment.json').read_text())
    profiles = json.loads((switch.BUNDLE / 'profiles.json').read_text())
    assert profiles['mistral']['container'] == prepare.NAME
    assert profiles['mistral']['execution'] == 'cuda-graphs'
    assert profiles['mistral-eager']['container'] == prepare.EAGER_NAME
    assert profiles['mistral-eager']['max_model_len'] == 262144
    graph = switch.inspect(prepare.NAME)
    eager = switch.inspect(prepare.EAGER_NAME)
    original = json.loads((Path(deployment['backup']) / 'mistral-container-before.json').read_text())
    assert eager['Id'] == original['Id'] and eager['Config'] == original['Config']
    assert eager['Image'] == original['Image']
    assert {m['Destination']: m for m in eager['Mounts']} == {m['Destination']: m for m in original['Mounts']}
    assert not eager['State']['Running'] and eager['HostConfig']['RestartPolicy']['Name'] == 'no'
    assert graph['State']['Running'] and not graph['State']['OOMKilled']
    assert graph['HostConfig']['RestartPolicy']['Name'] == 'unless-stopped'
    args = graph['Config']['Cmd']
    assert '--enforce-eager' not in args and '--speculative-config' not in args
    assert json.loads(args[args.index('--compilation-config') + 1]) == prepare.GRAPH_CONFIG
    assert args[args.index('--max-model-len') + 1] == '262144'
    assert args[args.index('--kv-cache-memory-bytes') + 1] == str(8 * 1024**3)
    assert not switch.inspect('qwen38-fp4local')['State']['Running']
    assert not switch.inspect('qwen-image-sd')['State']['Running']
    logs = subprocess.check_output(['docker', 'logs', prepare.NAME], stderr=subprocess.STDOUT, text=True)
    assert 'Graph capturing finished' in logs
    assert 'setting cudagraph_mode=NONE' not in logs
    switch.wait_ready(prepare.NAME, profiles['mistral']['model'], 10, 262144)
    if switch.active_requests():
        raise RuntimeError('Wait for active requests before checking speed')
    models = bench.api('/v1/models')['data']
    assert {'mistral-small-4', 'qwen3.8-flash-next'} <= {m['id'] for m in models}
    assert all(m['max_model_len'] == 262144 for m in models)
    alias = bench.api('/v1/chat/completions', {
        'model': 'qwen3.8-flash-next', 'messages': [{'role': 'user', 'content': 'Reply with CUDA_OK.'}],
        'max_tokens': 32, 'temperature': 0, 'reasoning_effort': 'low',
        'chat_template_kwargs': {'enable_thinking': False}}, timeout=120)['choices'][0]['message']
    assert 'CUDA_OK' in (alias.get('content') or ''), alias
    bench.stream('Explain database transactions in detail.', 64)
    streams = [bench.stream(prompt, 384) for prompt in bench.PROMPTS]
    tool = bench.verify_tools()
    result = {'context': 262144, 'cuda_graph_capture_confirmed': True, 'eager_original_preserved': True,
              'restart': 'unless-stopped', 'images_stopped': True, 'stream_requests': streams,
              'alias_compat_answer': alias['content'],
              'median_decode_tps': statistics.median(x['decode_tps'] for x in streams), 'tool_check': tool}
    (switch.BUNDLE / 'cuda-graphs-check.json').write_text(json.dumps(result, indent=2, ensure_ascii=False))
    print(json.dumps({k: v for k, v in result.items() if k != 'stream_requests'}, indent=2, ensure_ascii=False))


if __name__ == '__main__':
    with (switch.BUNDLE / 'switch.lock').open('w') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        main()
