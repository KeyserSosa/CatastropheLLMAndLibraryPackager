import http.client
import importlib.util
import json
import os
from pathlib import Path
import contextlib
import io
import sys
import threading
import time
import unittest
from unittest.mock import patch

import test_compose_provider as provider
from core import compose, paths, library


class Endpoint(provider.Endpoint):
    def do_GET(self):
        if self.path.startswith('/catalog/v2/entries'):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(self.server.feed)
        else:
            super().do_GET()

    def do_POST(self):
        if self.path != '/api/pull':
            return super().do_POST()
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        name = body['model']
        self.server.pulls.append((name, body['stream']))
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b'{"status":"pulling","completed":2,"total":4}\n')
        if name != 'broken':
            self.server.data['/api/tags']['models'].append({'name': name})
            self.wfile.write(b'{"status":"success"}\n')


class Panel(unittest.TestCase):
    def setUp(self):
        from http.server import HTTPServer

        def fixture(address, handler):
            self.endpoint = HTTPServer(address, Endpoint)
            return self.endpoint

        with patch.object(provider, 'HTTPServer', fixture):
            provider.Provider.setUp(self)
        self.endpoint.pulls = []
        self.endpoint.feed = b'<feed/>'
        self.host = 'localhost:18899'
        self.lib = self.state / 'library'
        for key, value in dict(LOGS=str(self.state / 'logs'), LIB=str(self.lib), CHAT_PORT=13000,
                               LIBRARY_PORT=18090, LIBRARY_SELECTION=str(self.state / 'library-selection.txt')).items():
            change = patch.object(paths, key, value)
            change.start()
            self.addCleanup(change.stop)
        os.environ.update(OLLAMA_EXTERNAL='0', KIWIX_URL=self.url, PYTHONDONTWRITEBYTECODE='1')
        spec = importlib.util.spec_from_file_location('test_panel_server', 'panel/server.py')
        self.panel = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.panel)
        self.addCleanup(sys.modules.pop, 'configure-webui', None)
        server = self.panel.Server(('127.0.0.1', 0), self.panel.Handler)
        self.port = server.server_port
        self.addCleanup(server.server_close)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,))
        thread.start()
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        self.assertTrue('Docker Compose' in self.request('/'))

    def request(self, path, body=None, code=200, **headers):
        conn = http.client.HTTPConnection('127.0.0.1', self.port, timeout=5)
        try:
            h = {'Host': self.host, 'Origin': 'http://' + self.host, 'X-Token': self.panel.TOKEN, **headers}
            conn.request('GET' if body is None else 'POST', path, json.dumps(body), h)
            response = conn.getresponse()
            raw = response.read().decode()
            self.assertEqual(response.status, code, raw[:100] if path != '/' else '')
            return raw if path == '/' else json.loads(raw)
        finally:
            conn.close()

    def job(self, action, model, expected='done'):
        job = self.request('/api/models/' + action, {'name': model})['job']
        for _ in range(200):
            result = self.request('/api/jobs/' + job)
            if result['status'] != 'running':
                break
            time.sleep(.02)
        self.assertEqual(result['status'], expected, result['lines'])
        return result['lines']

    def test_controls(self):
        html = self.request('/')
        for control in ('model', 'installed', 'pull', 'configure', 'collections', 'download', 'progress'):
            self.assertTrue(f'id="{control}"' in html, control)
        self.assertIn('docker compose restart kiwix', html)
        self.assertNotIn('/api/run', html)

    def test_library_no_native_path_or_false_success(self):
        from core import util
        self.assertNotIn(paths.BIN, util.env()['PATH'].split(os.pathsep))
        selection = Path(paths.LIBRARY_SELECTION)
        selection.write_text('wikipedia|missing_\n')
        folder = self.state / 'wikipedia'
        folder.mkdir()
        (folder / 'index.html').write_text('nothing')
        with patch.object(library, 'BASE', self.state.as_uri()), patch.object(library, 'UPDATED_FLAG', str(self.state / 'updated')):
            with contextlib.redirect_stdout(io.StringIO()) as output:
                self.assertEqual(library.download(str(selection), reload=True), 1)
        self.assertIn('not found', output.getvalue())

    def test_library_progress_and_job_boundary(self):
        self.lib.mkdir(exist_ok=True)
        (self.lib / 'book.zim.part').write_bytes(b'partial')
        self.assertEqual(self.request('/api/status')['partial_bytes'], 7)
        self.request('/api/library/download', {'ids': ['unknown']}, 400)
        self.assertEqual(self.request('/api/jobs'), [])

    def test_empty_and_live(self):
        status = self.request('/api/status')
        self.assertEqual(status['chat_url'], 'http://localhost:13000')
        self.assertEqual(status['library_url'], 'http://localhost:18090')
        self.assertFalse(status['assistant'])
        self.assertFalse(status['library'])
        self.assertTrue(status['provider'])
        self.data['/api/tags'] = None
        self.assertFalse(self.request('/api/status')['provider'])
        self.lib.mkdir(exist_ok=True)
        (self.lib / 'book.zim').write_bytes(b'fixture')
        self.endpoint.feed = b'<feed xmlns="http://www.w3.org/2005/Atom"><entry><link type="text/html" href="/content/book"/></entry></feed>'
        self.assertTrue(self.request('/api/status')['library'])
        self.endpoint.feed = b'<feed/>'
        self.assertFalse(self.request('/api/status')['library'])

    def test_guards_and_conflicts(self):
        self.request('/', code=403, Host='localhost:8899')
        self.request('/api/card', code=403)
        self.request('/api/models/select', {'name': 'small'}, 403, Origin='')
        for header in ({'Origin': 'http://localhost:8899'}, {'Origin': 'https://' + self.host}, {'X-Token': 'bad'}):
            self.request('/api/models/select', {'name': 'small'}, 403, **header)
        for path in ('run', 'models/remove', 'library/remove', 'settings', 'folders', 'jobs/abcdabcd/stop'):
            self.request('/api/' + path, {'action': 'start'}, 403)
        self.request('/api/models/select', {'name': '../bad'}, 400)
        self.assertEqual(self.request('/api/jobs'), [])
        self.panel.JOBS.append(self.panel.Job('library', 'Library', []))
        self.request('/api/models/select', {'name': 'small'}, 409)
        self.request('/api/library/download', {'ids': ['wikipedia_en_all_maxi']}, 409)

    def test_external(self):
        os.environ['OLLAMA_EXTERNAL'] = self.panel.ENV['OLLAMA_EXTERNAL'] = '1'
        self.request('/api/models/pull', {'name': 'small'}, 403)
        self.request('/api/models/select', {'name': 'missing'}, 400)
        self.job('select', 'small')
        self.assertTrue(self.request('/api/status')['assistant'])
        self.assertFalse(self.endpoint.pulls)

    def test_stream_and_reconfigure(self):
        self.data['/api/tags']['models'].clear()
        lines = self.job('pull', 'small')
        self.assertTrue(any('50%' in line for line in lines))
        self.job('pull', 'small')
        self.assertEqual(self.endpoint.pulls, [('small', True), ('nomic-embed-text', True)])
        self.assertTrue(self.request('/api/status')['assistant'])
        self.data['/api/v1/models/model?id=offline-assistant'] = None
        self.assertFalse(self.request('/api/status')['assistant'])
        self.job('select', 'small')
        (self.state / 'loader.js').write_text('reset')
        self.assertFalse(self.request('/api/status')['assistant'])
        self.job('select', 'small')
        self.assertTrue(self.request('/api/status')['assistant'])
        self.job('pull', 'broken', 'failed')
        self.assertEqual(compose.selected_model(), 'small')
        self.data['/ollama/config']['OLLAMA_BASE_URLS'] = ['http://other']
        self.job('pull', 'other', 'failed')
        self.assertNotIn(('other', True), self.endpoint.pulls)

    def test_library_selection(self):
        items = self.request('/api/library')['items']
        self.assertFalse(any(i['selected'] for i in items))
        self.request('/api/library/download', {'ids': []}, 400)
        self.request('/api/library/selection', {'selected': ['bad']}, 400)
        self.request('/api/library/selection', {'selected': [items[0]['id']]})
        self.assertEqual([i['id'] for i in self.request('/api/library')['items'] if i['selected']], [items[0]['id']])
        self.assertEqual(len(library.read_items_file(paths.LIBRARY_SELECTION)), 1)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            self.assertNotEqual(library.download(str(self.state / 'missing')), 0)
        self.assertIn('Select collections', output.getvalue())
