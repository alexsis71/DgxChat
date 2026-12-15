#!/usr/bin/env python3
"""Pass-through перед llama-swap: имя модели, совпавшее с работающей по основному адресу, идёт прямо в контейнер.

llama-swap знает только модели из своего конфига и при запросе другой модели переключает контейнеры.
Если клиент вручную ввёл имя модели, которая уже работает по основному адресу (например, сторонний
контейнер на 8002), этот прокси отправляет запрос прямо туда — переключение не требуется. Имена из
каталога llama-swap и все остальные запросы идут в llama-swap как раньше.

Запуск: python3 pass_through.py --listen 127.0.0.1:8034 --llama-swap http://127.0.0.1:8032 --main http://127.0.0.1:8002
"""
import argparse
import http.client
import json
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from model_control import ALIASES, CONTROL_PATH, ModelControl, SwitchError

HOP_HEADERS = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization",
               "te", "trailer", "transfer-encoding", "upgrade"}
INFERENCE_PATHS = ("/v1/chat/completions", "/v1/completions")
CATALOG_TIMEOUT = 4
CONNECT_TIMEOUT = 5
READ_TIMEOUT = 600
CHUNK = 16384


def log(message):
    print(message, flush=True)


def parse_thinking_map(text):
    """Карта уровней размышлений DgxChat → уровни модели основного адреса («off=no_think,medium=high»)."""
    mapping = {}
    for pair in text.split(","):
        pair = pair.strip()
        if not pair:
            continue
        source, sep, target = pair.partition("=")
        if not sep or not source.strip() or not target.strip():
            raise ValueError("bad thinking map entry: " + pair)
        mapping[source.strip()] = target.strip()
    return mapping


def catalog_ids(base_url):
    """Имена моделей (id и aliases) из /v1/models; None, если сервер недоступен."""
    parts = urlsplit(base_url)
    try:
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=CATALOG_TIMEOUT)
        try:
            conn.request("GET", "/v1/models")
            reply = conn.getresponse()
            if reply.status != 200:
                return None
            data = json.loads(reply.read())
        finally:
            conn.close()
    except (OSError, ValueError):
        return None
    ids = set()
    for row in data.get("data") or []:
        if isinstance(row, dict) and isinstance(row.get("id"), str):
            ids.add(row["id"])
            ids.update(alias for alias in row.get("aliases") or [] if isinstance(alias, str))
    return ids


class PassThrough(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    llama_swap = "http://127.0.0.1:8032"
    main_url = "http://127.0.0.1:8002"
    thinking_map = {}
    inkling_thinking_map = {}
    control = None

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        if self.control and self.path in (CONTROL_PATH, '/v1/models'):
            state = self.control.snapshot()
            if self.path == CONTROL_PATH:
                self.send_json(200, state)
            else:
                models = sorted(state['models'], key=lambda row: row['id'] != state['active_model'])
                self.send_json(200, {'object': 'list', 'data': [
                    {'id': row['id'], 'object': 'model', 'owned_by': 'dgx', 'max_model_len': 262144}
                    for row in models]})
            return
        self.forward(self.llama_swap)

    def do_HEAD(self):
        self.forward(self.llama_swap)

    def do_PUT(self):
        self.forward(self.llama_swap)

    def do_DELETE(self):
        self.forward(self.llama_swap)

    def do_POST(self):
        if self.control and self.path == CONTROL_PATH:
            self.select_model()
            return
        body = self.read_body()
        if self.control and self.path in INFERENCE_PATHS:
            self.forward_managed(body)
            return
        target = self.llama_swap
        if self.path in INFERENCE_PATHS:
            model = self.model_name(body)
            if model == "qwen4-35b-a3b-nvfp":
                data = json.loads(body)
                model = data["model"] = "qwen4-35b-a3b-nvfp4"
                body = json.dumps(data, ensure_ascii=False).encode()
            if model:
                known = catalog_ids(self.llama_swap)
                if known is None or model not in known:
                    running = catalog_ids(self.main_url)
                    if running and model in running:
                        target = self.main_url
                        log("pass-through: model %s -> %s (no swap)" % (model, self.main_url))
        if target == self.main_url and model == "hy4-flash" and self.thinking_map:
            body = self.normalize_thinking(body)
        self.forward(target, body)

    def select_model(self):
        try:
            length = int(self.headers.get('Content-Length', '0'))
            if self.headers.get('Transfer-Encoding') or not 1 <= length <= 2048:
                self.close_connection = True
                raise ValueError('invalid length')
            payload = json.loads(self.rfile.read(length))
            if not isinstance(payload, dict) or set(payload) != {'model'}:
                raise ValueError('invalid body')
            status, state = self.control.select(payload['model'])
            self.send_json(status, state)
        except ValueError:
            self.send_error_json(400, 'Ожидается JSON с полем model.')
        except SwitchError as error:
            self.send_error_json(error.status, str(error))
        except (OSError, subprocess.SubprocessError) as error:
            log(f'model-switch: {error}')
            self.send_error_json(503, 'Сервис переключения моделей недоступен.')

    def forward_managed(self, body):
        model = self.model_name(body)
        if model in ALIASES:
            data = json.loads(body)
            model = data['model'] = ALIASES[model]
            body = json.dumps(data, ensure_ascii=False).encode()
        if model == 'hy4-flash' and self.thinking_map:
            body = self.normalize_thinking(body)
        elif model == 'inkling-2-mini-uncensored-nvfp4' and self.inkling_thinking_map:
            body = self.normalize_thinking(body, self.inkling_thinking_map)
        try:
            with self.control.inference(model) as target:
                self.forward(target, body)
        except SwitchError as error:
            self.send_error_json(error.status, str(error))
        except (OSError, subprocess.SubprocessError) as error:
            log(f'model-switch inference: {error}')
            self.send_error_json(503, 'Сервис моделей DGX недоступен.')

    def normalize_thinking(self, body, mapping=None):
        """Уровни размышлений DgxChat (off/low/medium/xhigh) → уровни модели.

        «off» клиент выражает как chat_template_kwargs.enable_thinking=false; явный
        reasoning_effort главнее. Запросы в llama-swap не меняются.
        """
        mapping = self.thinking_map if mapping is None else mapping
        try:
            data = json.loads(body)
        except ValueError:
            return body
        if not isinstance(data, dict):
            return body
        effort = data.get("reasoning_effort")
        kwargs = data.get("chat_template_kwargs")
        if isinstance(effort, str):
            mapped = mapping.get(effort)
            if not mapped:
                return body
            data["reasoning_effort"] = mapped
        elif isinstance(kwargs, dict) and kwargs.get("enable_thinking") is False:
            mapped = mapping.get("off")
            if not mapped:
                return body
            data["reasoning_effort"] = mapped
        else:
            return body
        return json.dumps(data, ensure_ascii=False).encode()

    def read_body(self):
        if self.headers.get("Transfer-Encoding", "").lower() == "chunked":
            body = bytearray()
            while True:
                size = int(self.rfile.readline().strip() or b"0", 16)
                if size == 0:
                    self.rfile.readline()
                    break
                body += self.rfile.read(size)
                self.rfile.readline()
            return bytes(body)
        length = int(self.headers.get("Content-Length") or 0)
        return self.rfile.read(length) if length else b""

    @staticmethod
    def model_name(body):
        try:
            model = json.loads(body).get("model")
        except (ValueError, AttributeError):
            return ""
        return model if isinstance(model, str) else ""

    def forward(self, target, body=None):
        parts = urlsplit(target)
        headers = {key: value for key, value in self.headers.items()
                   if key.lower() not in HOP_HEADERS | {"host", "content-length"}}
        conn = http.client.HTTPConnection(parts.hostname, parts.port or 80, timeout=CONNECT_TIMEOUT)
        try:
            conn.request(self.command, self.path, body=body, headers=headers)
            conn.sock.settimeout(READ_TIMEOUT)
            reply = conn.getresponse()
        except OSError as error:
            conn.close()
            self.send_error_json(502, "upstream %s unavailable: %s" % (target, error))
            return
        try:
            self.send_response(reply.status)
            length = reply.getheader("Content-Length")
            chunked = length is None
            for key, value in reply.getheaders():
                if key.lower() in HOP_HEADERS:
                    continue
                self.send_header(key, value)
            if chunked:
                self.send_header("Transfer-Encoding", "chunked")
            self.end_headers()
            while True:
                block = reply.read1(CHUNK)
                if not block:
                    break
                if chunked:
                    self.wfile.write(b"%x\r\n" % len(block) + block + b"\r\n")
                else:
                    self.wfile.write(block)
                self.wfile.flush()
            if chunked:
                self.wfile.write(b"0\r\n\r\n")
                self.wfile.flush()
        except (OSError, http.client.HTTPException) as error:
            log("pass-through: %s %s interrupted: %s" % (self.command, self.path, error))
        finally:
            conn.close()

    def send_error_json(self, status, message):
        self.send_json(status, {"error": {"message": message}})

    def send_json(self, status, data):
        payload = json.dumps(data, ensure_ascii=False).encode()
        try:
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
        except OSError:
            pass


def serve(listen, llama_swap, main_url, thinking_map=None, managed=False, inkling_thinking_map=None):
    host, port = listen.rsplit(":", 1)
    handler = type("Handler", (PassThrough,), {"llama_swap": llama_swap, "main_url": main_url,
                                               "thinking_map": thinking_map or {},
                                               "inkling_thinking_map": inkling_thinking_map or {},
                                               "control": ModelControl(llama_swap, log) if managed else None})
    server = ThreadingHTTPServer((host, int(port)), handler)
    log("pass-through listening on %s (llama-swap %s, main %s, thinking map %s, inkling map %s)"
        % (listen, llama_swap, main_url, thinking_map or {}, inkling_thinking_map or {}))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--listen", default="127.0.0.1:8034")
    parser.add_argument("--llama-swap", default="http://127.0.0.1:8032")
    parser.add_argument("--main", default="http://127.0.0.1:8002")
    parser.add_argument("--managed", action="store_true", help="enable explicit DGX model selection")
    parser.add_argument("--thinking-map", default="",
                        help="уровни DgxChat → уровни модели основного адреса, напр. off=no_think,medium=high,xhigh=max")
    parser.add_argument("--inkling-thinking-map", default="",
                        help="уровни DgxChat → уровни Inkling, напр. off=none")
    args = parser.parse_args()
    server = serve(args.listen, args.llama_swap, args.main, parse_thinking_map(args.thinking_map), args.managed,
                   parse_thinking_map(args.inkling_thinking_map))
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        pass
    finally:
        server.shutdown()


if __name__ == "__main__":
    sys.exit(main())
