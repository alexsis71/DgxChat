"""Backport dense-EAGLE loader and embedding compatibility into a stopped experiment."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import tempfile

MODULE = '/usr/local/lib/python3.12/dist-packages/vllm/model_executor/models/mistral_large_3_eagle.py'
EXPECTED = '96bd09c291eea62d9d167b892c5602fbe29cf490f79629d9dfdae9e0d58d4aa6'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('container')
    parser.add_argument('--artifacts', type=Path, required=True)
    args = parser.parse_args()
    if not args.container.startswith('mistral-small4-exp-'):
        raise SystemExit('Only mistral-small4-exp-* containers are permitted')
    info = json.loads(subprocess.check_output(['docker', 'inspect', args.container]))[0]
    if info['State']['Running']:
        raise SystemExit('Stop the experimental container before patching')
    draft = next(m for m in info['Mounts'] if m['Destination'] == '/draft')
    params = json.loads((Path(draft['Source']) / 'params.json').read_text())
    assert params['moe'] is None and params['n_layers'] == 2
    args.artifacts.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / 'mistral_large_3_eagle.py'
        subprocess.run(['docker', 'cp', args.container + ':' + MODULE, str(path)], check=True)
        original = path.read_bytes()
        assert hashlib.sha256(original).hexdigest() == EXPECTED, 'Unexpected vLLM source; inspect before patching'
        source = original.decode()
        anchor = '        self.vllm_config = vllm_config\n'
        assert source.count(anchor) == 1
        replacement = anchor + '''        # Dense two-layer Mistral EAGLE draft: inherited loader expects this flag.
        # Target model and production image remain unchanged.
        self.is_fused_shared_expert_enabled = False
        self.hidden_size = config.hidden_size
'''
        patched = source.replace(anchor, replacement)
        # Backport the current upstream embedding implementation: the old alias
        # calls SupportsMultiModal internals absent from this draft class.
        old = '    embed_input_ids = SupportsMultiModal.embed_input_ids  # type: ignore\n'
        assert patched.count(old) == 1
        patched = patched.replace(old, '''    def embed_input_ids(self, input_ids, multimodal_embeddings=None, *, is_multimodal=None):
        from .interfaces import _require_is_multimodal
        from .utils import _merge_multimodal_embeddings
        inputs_embeds = self.model.embed_input_ids(input_ids)
        if multimodal_embeddings is None or len(multimodal_embeddings) == 0:
            return inputs_embeds
        return _merge_multimodal_embeddings(
            inputs_embeds=inputs_embeds,
            multimodal_embeddings=multimodal_embeddings,
            is_multimodal=_require_is_multimodal(is_multimodal),
        )
''')
        compile(patched, str(path), 'exec')
        path.write_bytes(patched.encode())
        (args.artifacts / 'eagle-original.py').write_bytes(original)
        (args.artifacts / 'eagle-dense-loader-patched.py').write_bytes(path.read_bytes())
        subprocess.run(['docker', 'cp', str(path), args.container + ':' + MODULE], check=True)
        print(json.dumps({'container': args.container,
                          'sha256': hashlib.sha256(path.read_bytes()).hexdigest()}))


if __name__ == '__main__':
    main()
