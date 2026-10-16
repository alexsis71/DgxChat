"""Independent API probe; not evidence that the Delphi application compiled or ran."""
import argparse
import base64
import io
import json
import os
from pathlib import Path
import time

import requests
from PIL import Image


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--url', default='http://10.0.0.231:8010')
    parser.add_argument('--prompt', default='A small red robot holding a sign with the text "DGX Chat".')
    parser.add_argument('--size', default='1024x1024')
    parser.add_argument('--png', action='store_true')
    parser.add_argument('--reference', type=Path)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--token-env', default='DGX_MODEL_API_KEY')
    args = parser.parse_args()
    session = requests.Session()
    token = os.environ.get(args.token_env)
    if token:
        session.headers['Authorization'] = 'Bearer ' + token
    base = args.url.rstrip('/')

    def call(method, path, **kwargs):
        response = session.request(method, base + path, timeout=(5, 15), allow_redirects=False, **kwargs)
        if response.status_code not in (200, 202):
            raise RuntimeError(f'{path}: HTTP {response.status_code}')
        return response.json()

    cap = call('GET', '/sdcpp/v1/capabilities')
    w, h = map(int, args.size.lower().split('x'))
    limits = cap['limits']
    assert w % 32 == h % 32 == 0
    assert limits['min_width'] <= w <= limits['max_width']
    assert limits['min_height'] <= h <= limits['max_height']
    prompt = args.prompt
    if args.png:
        prompt = 'This is an RGBA image with transparency. ' + prompt + ' The background is transparent.'
    body = dict(prompt=prompt, width=w, height=h, batch_count=1,
                output_format='png' if args.png else 'jpeg', output_compression=85,
                preview='proj' if 'proj' in cap.get('preview_modes', []) else 'none')
    if args.reference:
        body['ref_images'] = [base64.b64encode(args.reference.read_bytes()).decode()]
    job_id = call('POST', '/sdcpp/v1/img_gen', json=body)['id']
    if not job_id or any(not (c.isascii() and (c.isalnum() or c in '_-')) for c in job_id):
        raise RuntimeError('Invalid job id')
    print('Accepted:', job_id)
    complete = False
    try:
        deadline = time.monotonic() + 900
        while time.monotonic() < deadline:
            job = call('GET', '/sdcpp/v1/jobs/' + job_id)
            status = job['status']
            preview = job.get('preview') or {}
            print(status, preview.get('step', 0), '/', preview.get('total_steps', 0))
            if status == 'completed':
                raw = base64.b64decode(job['result']['images'][0]['b64_json'], validate=True)
                with Image.open(io.BytesIO(raw)) as image:
                    image.verify()
                args.output.parent.mkdir(parents=True, exist_ok=True)
                args.output.write_bytes(raw)
                complete = True
                print('PASS:', args.output)
                return 0
            if status in ('failed', 'cancelled'):
                raise RuntimeError('Generation ' + status)
            if status not in ('queued', 'generating'):
                raise RuntimeError('Unexpected status: ' + status)
            time.sleep(1)
        raise TimeoutError('Image generation exceeded 15 minutes')
    finally:
        if not complete:
            try:
                call('POST', '/sdcpp/v1/jobs/' + job_id + '/cancel', json={})
            except Exception:
                pass


if __name__ == '__main__':
    raise SystemExit(main())
