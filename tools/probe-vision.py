"""Read-only inference smoke test. Never prints request headers or image data.

Run with ai_env Python. --payload accepts output of CameraVisionTests.exe
to exercise the real Delphi content serializer. Without it this tests only
server vision capability using an independent synthetic fixture.
"""
import argparse
import base64
import io
import json

import requests
from PIL import Image, ImageDraw

parser = argparse.ArgumentParser()
parser.add_argument('--url', default='http://10.0.0.231:8002/v1/chat/completions')
parser.add_argument('--model', default='qwen3.8-flash-next')
parser.add_argument('--payload')
parser.add_argument('--images', type=int, choices=(1, 3), default=1)
args = parser.parse_args()
if args.payload:
    with open(args.payload, encoding='utf-8-sig') as stream:
        payload = json.load(stream)
    payload['model'] = args.model
    mode = 'Delphi serializer payload'
else:
    image = Image.new('RGB', (320, 240), 'white')
    draw = ImageDraw.Draw(image)
    draw.rectangle((25, 25, 135, 210), fill='red')
    draw.ellipse((180, 60, 285, 165), fill='blue')
    buffer = io.BytesIO()
    image.save(buffer, format='JPEG')
    payload = {'model': args.model, 'max_tokens': 160,
               'chat_template_kwargs': {'enable_thinking': False},
               'messages': [{'role': 'user', 'content': [
                   {'type': 'text', 'text': 'Describe the two colored shapes and their left/right positions in one sentence.'},
                   {'type': 'image_url', 'image_url': {'url': 'data:image/jpeg;base64,' + base64.b64encode(buffer.getvalue()).decode('ascii')}}]}]}
    mode = 'server capability only (not the Delphi app)'
    if args.images > 1:
        payload['messages'][0]['content'].extend([payload['messages'][0]['content'][-1]] * (args.images - 1))
payload['stream'] = True
payload['stream_options'] = {'include_usage': True}
reply = []
done = False
finish = None
print('Probe:', mode)
with requests.post(args.url, json=payload, stream=True, timeout=(10, 90)) as response:
    print('HTTP:', response.status_code)
    response.raise_for_status()
    for line in response.iter_lines():
        if not line.startswith(b'data:'):
            continue
        data = line[5:].strip()
        if data == b'[DONE]':
            done = True
            break
        event = json.loads(data)
        if 'error' in event:
            raise RuntimeError(event['error'].get('message', 'SSE error'))
        for choice in event.get('choices', []):
            reply.append(choice.get('delta', {}).get('content') or '')
            finish = choice.get('finish_reason') or finish
text = ''.join(reply)
print('Reply:', text)
print('finish_reason:', finish, 'DONE:', done)
assert done and finish == 'stop', 'Incomplete stream'
assert text.strip(), 'No answer'
if not args.payload:
    normalized = text.lower()
    assert all(word in normalized for word in ('red', 'blue', 'left', 'right')), 'Unexpected fixture recognition'
