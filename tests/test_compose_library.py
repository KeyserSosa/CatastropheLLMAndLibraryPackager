import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import os
import runpy
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch


class Library(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append(self.path)
        if self.path == '/content/book/alias':
            self.send_response(302)
            self.send_header('Location', '/content/book/Hello%20there')
            self.end_headers()
            return
        if self.path == '/content/book/redirect':
            self.send_response(302)
            self.send_header('Location', f'http://localhost:{self.server.server_port}/forbidden')
            self.end_headers()
            return
        data = {
            '/catalog/v2/entries': '<feed xmlns="http://www.w3.org/2005/Atom"><entry>'
                '<link type="text/html" href="/content/book"/><title>Wikipedia</title></entry></feed>',
            '/suggest': '[]',
            '/search': '<rss><item><link>/content/book/Hello%20there</link></item>'
                       '<item><link>/forbidden</link></item></rss>',
            '/content/book/Hello%20there': '<p>Offline article</p>',
        }
        self.send_response(200)
        self.end_headers()
        self.wfile.write(data.get(self.path.split('?')[0], 'unexpected').encode())


class LibraryTool(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(('127.0.0.1', 0), Library)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.calls = server.calls = []
        self.service = f'http://127.0.0.1:{server.server_port}'
        self.public = 'http://localhost:18090'
        with patch.dict(os.environ, LOCALLLM_COMPOSE='1', KIWIX_URL=self.service), \
                patch('core.paths.LIBRARY_PORT', 18090), patch.object(sys, 'path', sys.path.copy()):
            config = runpy.run_path('configure-webui.py')
            source = config['library_tool_source']()
        # Host tests need valve defaults, not WebUI's schema machinery.
        try:
            import pydantic
        except ImportError:
            pydantic = SimpleNamespace(BaseModel=object, Field=lambda default, **kw: default)
        namespace = {}
        with patch.dict(sys.modules, pydantic=pydantic):
            exec(source, namespace)
        self.tool = namespace['Tools']()

    def test_round_trip(self):
        citations = []
        async def emit(event):
            if event['type'] == 'citation':
                citations.append(event['data']['source']['url'])
        result = asyncio.run(self.tool.search_library('hello', __event_emitter__=emit))
        self.assertEqual(citations, [self.public + '/content/book/Hello%20there'])
        self.assertIn(citations[0], result)
        self.assertNotIn(self.service, result)
        self.assertIn('Offline article', result)
        self.assertEqual(asyncio.run(self.tool.read_library_article(citations[0])), 'Offline article')
        self.assertNotIn('/forbidden', self.calls)

    def test_rejects_before_request(self):
        for url in ['http://localhost:8090/content/book/a', 'http://[bad', self.service + '/content/book/a',
                    'http://localhost:18090@elsewhere/content/book/a', '//localhost:18090/content/book/a',
                    self.public + '/search', self.public + '/content/book/%2e%2e/other',
                    self.public + '/content/book/%252e%252e/other', self.public + '/content/book/a%2fb',
                    self.public + '/content/book/a?foo', self.public + '/content/book/\\bad']:
            with self.subTest(url=url):
                self.assertIn('Could not read', asyncio.run(self.tool.read_library_article(url)))
                self.assertEqual(self.calls, [])

    def test_local_alias(self):
        result = asyncio.run(self.tool.read_library_article(self.public + '/content/book/alias'))
        self.assertEqual(result, 'Offline article')
        self.assertEqual(self.calls, ['/content/book/alias', '/content/book/Hello%20there'])

    def test_redirect(self):
        result = asyncio.run(self.tool.read_library_article(self.public + '/content/book/redirect'))
        self.assertIn('Could not read', result)
        self.assertEqual(self.calls, ['/content/book/redirect'])
