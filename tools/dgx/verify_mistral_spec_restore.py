"""Check live rollback against the pre-experiment snapshot without printing env."""
import json

import benchmark_mistral_spec as bench


def main():
    before = json.loads((bench.ROOT / 'baseline-inspect.json').read_text())
    after = bench.inspect(bench.ORIGINAL)
    assert after['Id'] == before['Id'], 'Original container was replaced'
    assert after['Image'] == before['Image']
    assert after['Config'] == before['Config']
    assert after['HostConfig'] == before['HostConfig']
    assert after['Mounts'] == before['Mounts']
    assert after['State']['Running'] and not after['State']['OOMKilled']
    for name in [*bench.NAMES, 'qwen38-fp4local', 'qwen-image-sd']:
        assert not bench.inspect(name)['State']['Running'], name
    profiles = bench.ROOT.parent / 'profiles.json'
    assert profiles.read_bytes() == (bench.ROOT / 'profiles-before.json').read_bytes()
    models = bench.api('/v1/models')
    assert all(model['max_model_len'] == 262144 for model in models['data'])
    assert {'mistral-small-4', 'qwen3.8-flash-next'} <= {model['id'] for model in models['data']}
    reply = bench.stream('Ответь одним словом: сколько будет два плюс два?', 64)
    assert '4' in reply['text'] or 'четыре' in reply['text'].lower(), reply
    tools = bench.verify_tools()
    control = bench.stream(bench.PROMPTS[0], 384)
    bench.save('rollback-control.json', control)
    result = {'original_container_preserved': True, 'image_and_config_preserved': True,
              'profiles_unchanged': True, 'context': 262144,
              'experiments_stopped': True, 'images_stopped': True,
              'api_answer': reply['text'], 'tool_check': tools,
              'baseline_control_decode_tps': control['decode_tps']}
    bench.save('rollback-verification.json', result)
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()
