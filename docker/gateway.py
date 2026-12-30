"""Fixed-origin inference access for externally managed Ollama."""
import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import re
from urllib.parse import urlsplit


MAX_BODY = 8 * 1024 * 1024
READS = {'/api/tags', '/api/version', '/api/ps'}
INFERENCE = {'/api/show', '/api/chat', '/api/generate', '/api/embed', '/api/embeddings'}


class Gateway(ThreadingHTTPServer):
    def __init__(self, address, origin):
        if not re.fullmatch(r'https?://(?:[a-zA-Z0-9][a-zA-Z0-9.-]*|\[[0-9a-fA-F:]+\])(?::[0-9]{1,5})?/?', origin):
            raise ValueError('Invalid OLLAMA_URL origin')
        try:
            self.provider = urlsplit(origin)
            if self.provider.port == 0:
                raise ValueError
        except ValueError:
            raise ValueError('Invalid OLLAMA_URL origin') from None
        super().__init__(address, Handler)

    def handle_error(self, request, client_address):
        # Tracebacks can contain request or provider data.
        print('Gateway connection failed', flush=True)


def substantive(value):
    return isinstance(value, str) and bool(value.strip())


def substantive_message(item):
    return (isinstance(item, dict) and substantive(item.get('content'))
            and not any(key != 'content' and key.casefold() == 'content' for key in item))


def inference_body(path, raw):
    data = json.loads(raw.decode('utf-8'))
    if not isinstance(data, dict):
        raise ValueError
    # Ollama's Go decoder also matches case variants of JSON field names.
    for key in list(data):
        if key.casefold() == 'keep_alive':
            del data[key]
        elif not key.isascii() or key != key.lower():
            raise ValueError
    if path == '/api/chat':
        messages = data.get('messages')
        if not isinstance(messages, list) or not any(map(substantive_message, messages)):
            raise ValueError
    elif path in ('/api/generate', '/api/embeddings'):
        if not substantive(data.get('prompt')):
            raise ValueError
    elif path == '/api/embed':
        inputs = data.get('input')
        if not substantive(inputs) and not (isinstance(inputs, list) and inputs and all(map(substantive, inputs))):
            raise ValueError
    return json.dumps(data, allow_nan=False).encode()


class Handler(BaseHTTPRequestHandler):
    timeout = 30

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.forward(READS)

    def do_POST(self):
        self.forward(INFERENCE)

    def forward(self, routes):
        # BaseHTTPRequestHandler normalizes leading double slashes.
        if self.path not in routes or self.requestline.split()[1] != self.path:
            return self.send_error(403)
        lengths = self.headers.get_all('Content-Length', [])
        if 'Transfer-Encoding' in self.headers or 'Upgrade' in self.headers or len(lengths) > 1:
            return self.send_error(400)
        body = None
        if self.command == 'POST':
            if not lengths or not re.fullmatch('[0-9]{1,10}', lengths[0]):
                return self.send_error(400)
            size = int(lengths[0])
            if size > MAX_BODY:
                return self.send_error(413)
            try:
                raw = self.rfile.read(size)
                if len(raw) != size:
                    raise ValueError
                body = inference_body(self.path, raw)
            except (ValueError, RecursionError, OSError):
                return self.send_error(400)
        elif lengths and lengths != ['0']:
            return self.send_error(400)

        provider = self.server.provider
        connection = http.client.HTTPSConnection if provider.scheme == 'https' else http.client.HTTPConnection
        upstream = connection(provider.hostname, provider.port, timeout=600)
        try:
            try:
                upstream.request(self.command, self.path, body, {'Content-Type': 'application/json'})
                response = upstream.getresponse()
            except (OSError, http.client.HTTPException, ValueError):
                return self.send_error(502)
            with response:
                if response.status < 200 or 300 <= response.status < 400:
                    return self.send_error(502)
                self.send_response(response.status)
                kind = response.headers.get_content_type()
                if kind not in ('application/x-ndjson', 'application/ndjson', 'application/json'):
                    kind = 'application/octet-stream'
                self.send_header('Content-Type', kind)
                self.end_headers()
                # HTTP/1.0 close framing; don't buffer until generation finishes.
                while chunk := response.read1(65536):
                    self.wfile.write(chunk)
        finally:
            upstream.close()


if __name__ == '__main__':
    Gateway(('0.0.0.0', 11434), os.environ.get('OLLAMA_URL', '')).serve_forever()
