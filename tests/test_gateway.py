import http.client
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import runpy
import threading
import unittest


class Provider(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        body = self.rfile.read(int(self.headers.get('Content-Length', 0)))
        self.server.requests.append((self.command, self.path, self.headers, json.loads(body or '{}')))
        self.send_response(self.server.status)
        self.send_header('Location', '/api/delete')
        if self.server.status == 307:
            self.send_header('Content-Length', '0')
            self.end_headers()
            return
        self.send_header('Set-Cookie', 'example=value')
        self.send_header('Content-Type', 'application/x-ndjson')
        self.send_header('Transfer-Encoding', 'chunked')
        self.end_headers()
        for record in (b'{"done":false}\n', b'{"done":true}\n'):
            self.wfile.write(b'%x\r\n%s\r\n' % (len(record), record))
            self.server.release.wait(4)
        self.wfile.write(b'0\r\n\r\n')

    do_POST = do_GET


class GatewayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.module = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'docker/gateway.py'))

    def start(self, server):
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return server

    def setUp(self):
        bind = ('127.0.0.1', 0)
        self.provider = self.start(ThreadingHTTPServer(bind, Provider))
        self.provider.requests = []
        self.provider.status = 200
        self.provider.release = threading.Event()
        self.provider.release.set()
        self.host = f'127.0.0.1:{self.provider.server_port}'
        self.gateway = self.start(self.module['Gateway'](bind, 'http://' + self.host + '/'))

    def request(self, method, path, body=None, headers=None):
        client = http.client.HTTPConnection(*self.gateway.server_address, timeout=2)
        self.addCleanup(client.close)
        client.request(method, path, body, headers or {})
        response = client.getresponse()
        self.addCleanup(response.close)
        return response

    def test_inference(self):
        for name, fields in [('tags', None), ('version', None), ('ps', None), ('show', {}),
                             ('generate', {'prompt': 'hello'}), ('embed', {'input': ['hello']}),
                             ('embeddings', {'prompt': 'hello'}),
                             ('chat', {'messages': [{'role': 'user', 'content': 'hello'}]})]:
            method = 'GET' if fields is None else 'POST'
            path = '/api/' + name
            expected = {} if fields is None else dict(fields, model='test')
            body = None if fields is None else json.dumps(dict(expected, keep_alive=0, KEEP_ALIVE='0s'))
            response = self.request(method, path, body, {'Host': 'other', 'Authorization': 'example',
                                                       'X-HTTP-Method-Override': 'DELETE'})
            self.assertEqual(response.status, 200)
            self.assertNotIn('Location', response.headers)
            self.assertNotIn('Set-Cookie', response.headers)
            self.assertTrue(response.read())
            verb, target, headers, data = self.provider.requests[-1]
            self.assertEqual((verb, target, data), (method, path, expected))
            self.assertEqual(headers['Host'], self.host)
            self.assertNotIn('Authorization', headers)
            self.assertNotIn('X-HTTP-Method-Override', headers)

    def test_stream(self):
        self.provider.release.clear()
        try:
            response = self.request('POST', '/api/generate', '{"model":"test","prompt":"hello"}')
            self.assertEqual(response.headers['Content-Type'], 'application/x-ndjson')
            self.assertEqual(response.readline(), b'{"done":false}\n')
        finally:
            self.provider.release.set()
        self.assertEqual(response.read(), b'{"done":true}\n')

    def test_redirect(self):
        self.provider.status = 307
        response = self.request('GET', '/api/tags')
        self.assertEqual(response.status, 502)
        self.assertNotIn('Location', response.headers)
        self.assertEqual(len(self.provider.requests), 1)

    def test_rejected_routes(self):
        for method, path in [('GET', '/api/chat'), ('POST', '/api/tags'), ('DELETE', '/api/delete'),
                             ('POST', '/api/pull'), ('POST', '/api/create'), ('POST', '/api/push'),
                             ('POST', '/api/copy'), ('GET', '/api/tags?x'), ('GET', '//api/tags'),
                             ('GET', 'http://other/api/tags'), ('CONNECT', 'other:443')]:
            self.assertGreaterEqual(self.request(method, path, '{}').status, 400)
        self.assertFalse(self.provider.requests)

    def test_no_unload_or_empty_input(self):
        for name, fields in [('chat', {}), ('chat', {'messages': []}), ('chat', {'messages': [{}]}),
                             ('chat', {'messages': [{'content': '  '}]}), ('embed', {'input': ['']}),
                             ('chat', {'messages': [{'content': 'hello', 'CONTENT': ''}]}),
                             ('generate', {'prompt': ' '}), ('generate', {'prompt': 'x', 'Prompt': ''}),
                             ('embeddings', {'prompt': None})]:
            body = json.dumps(dict(fields, model='test', keep_alive=0))
            self.assertGreaterEqual(self.request('POST', '/api/' + name, body).status, 400)
        self.assertFalse(self.provider.requests)

    def test_framing_and_json(self):
        for body, headers in [('[]', {}), ('{', {}), ('', {'Content-Length': '999999999'}),
                              ('', {'Content-Length': '-1'}), ('{}', {'Transfer-Encoding': 'chunked'})]:
            self.assertGreaterEqual(self.request('POST', '/api/show', body, headers).status, 400)
        self.assertFalse(self.provider.requests)

    def test_origin(self):
        for origin in ('http://user@host', 'http://host/path', 'http://host?x', 'https://host#x',
                       'file:///tmp', 'http://host:99999', 'http://host\n'):
            with self.assertRaisesRegex(ValueError, '^Invalid OLLAMA_URL origin$'):
                self.module['Gateway'](('127.0.0.1', 0), origin)
