"""ASGI adapter for Qwen-style thinking controls on the dedicated Mistral endpoint."""
import json


def normalize_request(body):
    if not isinstance(body, dict):
        return body
    kwargs = body.get('chat_template_kwargs')
    if isinstance(kwargs, dict):
        kwargs = dict(kwargs)
        thinking = kwargs.pop('enable_thinking', None)
        # Qwen-specific template settings have no counterpart in Mistral's tokenizer.
        kwargs.pop('preserve_thinking', None)
        if thinking is False:
            body['reasoning_effort'] = 'none'
        elif thinking is True and not body.get('reasoning_effort'):
            body['reasoning_effort'] = 'high'
        if kwargs:
            body['chat_template_kwargs'] = kwargs  # Unknown template controls retain vLLM's validation error.
        else:
            body.pop('chat_template_kwargs', None)
    effort = body.get('reasoning_effort')
    if effort in ('minimal', 'low', 'medium', 'xhigh'):
        body['reasoning_effort'] = 'high'
    elif effort == 'off':
        body['reasoning_effort'] = 'none'
    return body


class ReasoningCompatibility:
    """Rewrite request JSON only; forward response streaming unchanged."""
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') != 'POST' or scope.get('path') != '/v1/chat/completions':
            return await self.app(scope, receive, send)
        chunks = []
        size = 0
        while True:
            message = await receive()
            if message['type'] == 'http.disconnect':
                return
            chunk = message.get('body', b'')
            size += len(chunk)
            if size > 64 * 1024**2:
                await send({'type': 'http.response.start', 'status': 413, 'headers': []})
                return await send({'type': 'http.response.body', 'body': b'Request exceeds 64 MiB'})
            chunks.append(chunk)
            if not message.get('more_body', False):
                break
        raw = b''.join(chunks)
        try:
            raw = json.dumps(normalize_request(json.loads(raw)), ensure_ascii=False).encode()
        except (ValueError, UnicodeDecodeError):
            pass  # Let vLLM report malformed JSON.
        scope = dict(scope)
        scope['headers'] = [(k, v) for k, v in scope.get('headers', []) if k.lower() != b'content-length']
        scope['headers'].append((b'content-length', str(len(raw)).encode()))
        delivered = False
        async def replay():
            nonlocal delivered
            if not delivered:
                delivered = True
                return {'type': 'http.request', 'body': raw, 'more_body': False}
            return await receive()
        await self.app(scope, replay, send)
