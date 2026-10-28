#!/usr/bin/env python3
"""Сервер для разработки веб-пилота: отдаёт статику из этой папки и проксирует /llm/* на сервер модели и /llm/images/* на sd-server.

Зачем прокси: страница и API должны быть одного origin (без CORS), как будет за Caddy на NAS. Заголовок Authorization
клиент присылает сам (ключ вводится в настройках страницы), здесь он только пересылается дальше.

Для LAN без ключа:
  python web/serve.py --llm-upstream http://10.8.0.10:8002 --images-upstream http://10.8.0.10:8010
Для публичного адреса (ключ вводится в настройках страницы):
  python web/serve.py
"""
import argparse
import http.client
import mimetypes
import os
import ssl
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

ROOT = os.path.dirname(os.path.abspath(__file__))
HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers", "transfer-encoding", "upgrade",
       "content-length", "host"}
MAX_BODY = 32 * 1024 * 1024


def make_handler(llm, images):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "dgxchat-web"

        def log_message(self, fmt, *args):
            sys.stderr.write("%s %s\n" % (self.address_string(), fmt % args))

        def _target(self):
            path = urlsplit(self.path)
            if path.path.startswith("/llm/images/"):
                return images, path.path[len("/llm/images"):], path.query
            if path.path.startswith("/llm/"):
                return llm, path.path[len("/llm"):], path.query
            return None, path.path, path.query

        def _proxy(self):
            base, rest, query = self._target()
            parts = urlsplit(base)
            length = int(self.headers.get("Content-Length") or 0)
            if length > MAX_BODY:
                return self._text(413, "body too large")
            body = self.rfile.read(length) if length else None
            headers = {k: v for k, v in self.headers.items() if k.lower() not in HOP and k.lower() != "accept-encoding"}
            conn_class = http.client.HTTPSConnection if parts.scheme == "https" else http.client.HTTPConnection
            kwargs = {"context": ssl.create_default_context()} if parts.scheme == "https" else {}
            conn = conn_class(parts.hostname, parts.port, timeout=300, **kwargs)
            url = parts.path.rstrip("/") + rest + ("?" + query if query else "")
            try:
                conn.request(self.command, url, body=body, headers=headers)
                reply = conn.getresponse()
            except OSError as error:
                return self._text(502, "upstream: %s" % error)
            self.send_response(reply.status)
            for key, value in reply.getheaders():
                if key.lower() not in HOP and key.lower() != "content-encoding":
                    self.send_header(key, value)
            # поток SSE отдаём кусками по мере прихода: длину заранее не знаем
            self.send_header("Transfer-Encoding", "chunked")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            try:
                while True:
                    chunk = reply.read1(8192) if hasattr(reply, "read1") else reply.read(8192)
                    if not chunk:
                        break
                    self.wfile.write(b"%x\r\n" % len(chunk) + chunk + b"\r\n")
                    self.wfile.flush()
                self.wfile.write(b"0\r\n\r\n")
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                conn.close()

        def _text(self, status, text):
            data = text.encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def _static(self):
            path = urlsplit(self.path).path
            if path in ("", "/"):
                path = "/index.html"
            full = os.path.normpath(os.path.join(ROOT, path.lstrip("/")))
            if not full.startswith(ROOT + os.sep) or not os.path.isfile(full) or os.path.basename(full) == "serve.py":
                return self._text(404, "not found")
            with open(full, "rb") as handle:
                data = handle.read()
            self.send_response(200)
            self.send_header("Content-Type", (mimetypes.guess_type(full)[0] or "application/octet-stream") +
                             ("; charset=utf-8" if full.endswith((".html", ".js", ".css", ".json", ".webmanifest")) else ""))
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if self._target()[0]:
                return self._proxy()
            return self._static()

        def do_POST(self):
            if self._target()[0]:
                return self._proxy()
            return self._text(404, "not found")

        do_PUT = do_DELETE = do_POST

    return Handler


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8800)
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--llm-upstream", default="https://ds888.dscloud.me:8002/llm")
    parser.add_argument("--images-upstream", default="https://ds888.dscloud.me:8002/llm/images")
    args = parser.parse_args()
    server = ThreadingHTTPServer((args.host, args.port), make_handler(args.llm_upstream, args.images_upstream))
    print("http://%s:%d  llm=%s  images=%s" % (args.host, args.port, args.llm_upstream, args.images_upstream))
    server.serve_forever()


if __name__ == "__main__":
    main()
