import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from unittest.mock import patch

from core import paths


class Endpoint(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.server.calls.append((self.command, self.path))
        body = self.server.data.get(self.path)
        self.send_response(404 if body is None else 200)
        self.end_headers()
        self.wfile.write(json.dumps(body if body is not None else {'detail': 'private-detail'}).encode())

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path == '/api/v1/tools/create':
            self.server.data['/api/v1/tools/id/offline_library'] = body
        elif self.path.startswith('/api/v1/models/'):
            self.server.data['/api/v1/models/model?id=offline-assistant'] = body
        self.do_GET()


class Provider(unittest.TestCase):
    def setUp(self):
        server = HTTPServer(('127.0.0.1', 0), Endpoint)
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.url = f'http://127.0.0.1:{server.server_port}'
        self.calls = server.calls = []
        self.data = server.data = {
            '/api/tags': {'models': [{'name': 'small:latest'}, {'name': 'nomic-embed-text'}]},
            '/health': {}, '/api/v1/auths/signin': {'token': 'fixture'},
            '/ollama/config': {'ENABLE_OLLAMA_API': True, 'OLLAMA_BASE_URLS': [self.url],
                               'OLLAMA_API_CONFIGS': {}},
            '/api/v1/retrieval/embedding': {'RAG_EMBEDDING_ENGINE': 'ollama', 'RAG_EMBEDDING_MODEL': 'nomic-embed-text',
                                           'ollama_config': {'url': self.url, 'key': ''}},
            '/api/v1/tools/create': {}, '/api/v1/models/create': {},
            '/api/v1/models/model/update': {}, '/api/v1/system_model/config': {'ENABLE_FOLLOW_UP_GENERATION': False},
            '/api/v1/configs/models': {'DEFAULT_MODELS': 'offline-assistant'},
        }
        tmp = tempfile.TemporaryDirectory(dir='tests')
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        env = patch.dict(os.environ, LOCALLLM_COMPOSE='1', OLLAMA_EXTERNAL='1',
                         LOCALLLM_STATE=str(self.state), WEBUI_STATIC_DIR=str(self.state),
                         OLLAMA_URL=self.url, WEBUI_URL=self.url, KIWIX_URL='http://kiwix:8090',
                         CHAT_PORT='13000', PANEL_PORT='18899', LIBRARY_PORT='18090')
        env.start()
        self.addCleanup(env.stop)
        state = patch.object(paths, 'STATE', str(self.state))
        state.start()
        self.addCleanup(state.stop)

    def test_native_ignores_compose_ports(self):
        env = dict(os.environ, LOCALLLM_COMPOSE='0')
        result = subprocess.check_output([sys.executable, '-B', '-c',
            'from core import paths as p; print(p.CHAT_PORT,p.PANEL_PORT,p.LIBRARY_PORT,p.LIB)'], env=env)
        self.assertEqual(result.decode().strip(), '3000 8899 8090 ' + paths.ROOT + '/library')

    def test_ports_and_data(self):
        result = subprocess.check_output([sys.executable, '-B', '-c',
            'from core import paths as p; print(p.CHAT_PORT,p.PANEL_PORT,p.LIBRARY_PORT,p.LIB,p.DOCS)'])
        self.assertEqual(result.decode().strip(), '13000 18899 18090 /data/library /data/documents')

    def test_selection(self):
        from core import compose
        self.assertIsNone(compose.selected_model())
        compose.select_model('owner/small:1.2-q4')
        for invalid in ('', None, 'a/../b', 'https://foo', 'a\nb', '-f', 'a:', 'nomic-embed-text:latest'):
            with self.assertRaises(ValueError):
                compose.select_model(invalid)
        self.assertEqual(compose.selected_model(), 'owner/small:1.2-q4')

    def test_provider(self):
        from core import compose, ollama
        self.assertTrue(compose.external())
        self.assertEqual(compose.provider_tags(), {'small:latest', 'nomic-embed-text'})
        for tag in ('small', 'nomic-embed-text'):
            self.data['/api/tags'] = {'models': [{'name': tag}]}
            with self.assertRaises(ollama.ExternalError):
                compose.check_models('small')
        self.assertEqual(self.calls, [('GET', '/api/tags')] * 3)
        for invalid in ('', 'file:///tmp', 'http://user@host', 'http://host:0',
                        'http://host:123/path', 'http://host;other', 'http://host?x'):
            with patch.dict(os.environ, OLLAMA_URL=invalid), self.assertRaises(ValueError):
                compose.provider_url()
        with HTTPServer(('127.0.0.1', 0), Endpoint) as unused:
            port = unused.server_port
        with patch.dict(os.environ, OLLAMA_URL=f'http://127.0.0.1:{port}'), self.assertRaises(ollama.ExternalError):
            compose.provider_tags()

    def configure(self, expected):
        from core import compose
        compose.select_model('small')
        run = subprocess.run([sys.executable, '-B', 'configure-webui.py', '1'],
                             capture_output=True, text=True, timeout=8)
        self.assertEqual(run.returncode, expected, run.stdout + run.stderr)
        self.assertNotIn('fixture', run.stdout + run.stderr)

    def test_mismatch_before_writes(self):
        self.data['/ollama/config']['OLLAMA_BASE_URLS'] = ['http://other:11434']
        self.configure(1)
        self.assertEqual(self.calls[-1], ('GET', '/ollama/config'))
        self.assertFalse((self.state / 'loader.js').exists())

    def test_embedding_mismatch_before_writes(self):
        self.data['/api/v1/retrieval/embedding']['ollama_config']['url'] = 'http://other:11434'
        self.configure(1)
        self.assertFalse((self.state / 'loader.js').exists())
        self.assertNotIn(('POST', '/api/v1/tools/create'), self.calls)

    def test_managed_setup(self):
        with patch.dict(os.environ, OLLAMA_EXTERNAL='0'):
            self.configure(0)
        self.assertIn(('GET', '/ollama/config'), self.calls)
        self.assertIn(('GET', '/api/v1/retrieval/embedding'), self.calls)
        self.assertNotIn(('GET', '/api/v1/machines/local'), self.calls)

    def test_compose_configuration_leaves_documents_alone(self):
        from core import compose
        compose.select_model('small')
        docs = self.state / 'documents'
        docs.mkdir()
        (docs / 'sample.txt').write_text('sample')
        self.data['/api/v1/knowledge/'] = [{'id': 'kb', 'name': 'Offline Documents'}]
        self.data['/api/v1/knowledge/kb/files?page=1'] = {'items': [{'filename': 'sample.txt'}]}
        for external in ('0', '1'):
            with self.subTest(external=external), patch.dict(os.environ, OLLAMA_EXTERNAL=external):
                self.calls.clear()
                run = subprocess.run([sys.executable, '-B', '-c',
                    'import runpy, sys; from core import paths; paths.DOCS = sys.argv.pop(); '
                    'runpy.run_path("configure-webui.py", run_name="__main__")', '1', str(docs)],
                    capture_output=True, text=True, timeout=8)
                self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
                self.assertFalse(any(path.startswith(('/api/v1/knowledge', '/api/v1/files'))
                                     for _, path in self.calls), self.calls)
                model = self.data['/api/v1/models/model?id=offline-assistant']
                self.assertEqual(model['meta']['knowledge'], [])
                self.assertNotIn('Offline Documents', model['params']['system'])

    def test_document_error_does_not_echo_response(self):
        import contextlib
        import io
        import runpy

        with patch.object(sys, 'path', sys.path.copy()), patch.object(paths, 'DOCS', str(self.state)):
            config = runpy.run_path('configure-webui.py')
            (self.state / 'sample.txt').write_text('sample')
            self.data['/api/v1/knowledge/create'] = None
            output = io.StringIO()
            with contextlib.redirect_stdout(output):
                config['sync_documents']('fixture')
            self.assertNotIn('private-detail', output.getvalue())
            self.assertIn('404', output.getvalue())

    def test_failed_default_is_not_success(self):
        self.data['/api/v1/configs/models'] = None
        self.configure(1)
        self.assertEqual(self.calls[-1], ('GET', '/api/v1/configs/models'))

    def test_repeat_setup(self):
        self.configure(0)
        self.configure(0)
        self.assertEqual(self.calls.count(('POST', '/api/v1/tools/create')), 1)
        self.assertEqual(self.calls.count(('POST', '/api/v1/models/create')), 1)
        self.assertFalse(any(path.startswith('/api/v1/machines/')
                             for _, path in self.calls))
        model = self.data['/api/v1/models/model?id=offline-assistant']
        self.assertEqual(model['base_model_id'], 'small:latest')
        self.assertIn('localhost:18090', model['params']['system'])
        self.assertNotIn('terminal', model['params']['system'].lower())
        loader = (self.state / 'loader.js').read_text()
        self.assertEqual(loader.count(':18090/'), 1)
        tool = self.data['/api/v1/tools/id/offline_library']['content']
        self.assertIn('http://kiwix:8090', tool)
        self.assertIn('http://localhost:18090', tool)
