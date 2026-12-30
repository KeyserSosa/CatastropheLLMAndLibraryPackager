import ast
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


def render(mode=None, settings='', check=True):
    try:
        probe = subprocess.run(['docker', 'compose', 'config', '--help'],
                               env={'PATH': os.environ['PATH']}, capture_output=True)
    except FileNotFoundError:
        raise unittest.SkipTest('Docker CLI unavailable')
    if probe.returncode:
        raise unittest.SkipTest('Docker Compose unavailable')
    with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
        env = Path(directory) / '.env'
        env.write_text(settings)
        cmd = ['docker', 'compose', '--env-file', str(env), '-f', 'compose.yaml']
        if mode:
            cmd.extend(['-f', f'compose.{mode}.yaml'])
        result = subprocess.run(cmd + ['config', '--format', 'json'], cwd=ROOT,
                                env={'PATH': os.environ['PATH']}, text=True, capture_output=True)
        if not check:
            return result
        if result.returncode or result.stderr:
            raise AssertionError(result.stderr)
        return json.loads(result.stdout)['services']


class ComposeTests(unittest.TestCase):
    def test_compose_modes(self):
        cpu = render()
        self.assertEqual(set(cpu), {'panel', 'kiwix', 'webui', 'ollama'})
        self.assertNotIn('deploy', cpu['ollama'])
        self.assertRegex(cpu['ollama']['image'], r'^ollama/ollama@sha256:[a-f0-9]{64}$')
        self.assertEqual(cpu['panel']['environment']['OLLAMA_URL'], 'http://ollama:11434')
        gpu = render('gpu')['ollama']['deploy']['resources']['reservations']['devices']
        self.assertEqual(gpu[0]['driver'], 'nvidia')
        self.assertEqual(gpu[0]['capabilities'], ['gpu'])
        missing = render('external', check=False)
        self.assertNotEqual(missing.returncode, 0)
        self.assertIn('OLLAMA_URL', missing.stderr)
        endpoint = 'http://provider:11434'
        external = render('external', f'OLLAMA_URL={endpoint}\n')
        self.assertEqual(set(external), {'panel', 'kiwix', 'webui', 'gateway'})
        gateway = external.pop('gateway')
        self.assertEqual(gateway['build']['target'], 'gateway')
        self.assertEqual(gateway['environment'], {'OLLAMA_URL': endpoint})
        for key in ('ports', 'volumes'):
            self.assertNotIn(key, gateway)
        self.assertNotIn(endpoint, json.dumps(external))
        route = 'http://gateway:11434'
        self.assertEqual(external['panel']['environment']['OLLAMA_EXTERNAL'], '1')
        self.assertEqual(external['panel']['environment']['OLLAMA_URL'], route)
        for key in ('OLLAMA_BASE_URL', 'OLLAMA_BASE_URLS', 'RAG_OLLAMA_BASE_URL'):
            self.assertEqual(external['webui']['environment'][key], route)
        stage = (ROOT / 'docker/Dockerfile').read_text().split('FROM base AS gateway')[1].split('FROM ')[0]
        self.assertIn('USER 1000:1000', stage)
        self.assertIn('COPY docker/gateway.py', stage)
        self.assertIn('!docker/gateway.py', (ROOT / '.dockerignore').read_text().splitlines())

    def test_managed_ollama_context_length(self):
        override = 'CHAT_PORT=13000\nOLLAMA_CONTEXT_LENGTH=32768\n'
        for mode, settings, expected in [
            (None, '', {'ollama': '16384'}),
            ('gpu', override, {'ollama': '32768'}),
            ('external', override + 'OLLAMA_URL=http://provider:11434\n', {}),
        ]:
            with self.subTest(mode=mode):
                services = render(mode, settings)
                contexts = {name: service['environment']['OLLAMA_CONTEXT_LENGTH']
                            for name, service in services.items()
                            if 'OLLAMA_CONTEXT_LENGTH' in service.get('environment', {})}
                self.assertEqual(contexts, expected)

    def test_loopback_only(self):
        for chat, panel, library, settings in [
            (3000, 8899, 8090, ''),
            (13000, 18899, 18090, 'CHAT_PORT=13000\nPANEL_PORT=18899\nLIBRARY_PORT=18090\n'),
        ]:
            services = render(settings=settings)
            ports = [(name, p['host_ip'], int(p['published']), p['target'])
                     for name, svc in services.items() for p in svc.get('ports', [])]
            self.assertCountEqual(ports, [('panel', '127.0.0.1', panel, 8899),
                                          ('webui', '127.0.0.1', chat, 8080),
                                          ('kiwix', '127.0.0.1', library, 8090)])
            env = services['panel']['environment']
            for key, value in dict(CHAT_PORT=chat, PANEL_PORT=panel, LIBRARY_PORT=library,
                                   LOCALLLM_COMPOSE=1, LOCALLLM_STATE='/data/state',
                                   WEBUI_URL='http://webui:8080', KIWIX_URL='http://kiwix:8090').items():
                self.assertEqual(env[key], str(value))
            self.assertEqual(services['webui']['environment'].get('LIBRARY_PORT'), str(library))
            self.assertEqual(services['webui']['environment']['CORS_ALLOW_ORIGIN'],
                             f'http://localhost:{chat};http://127.0.0.1:{chat}')

    def test_storage(self):
        services = render(settings='DATA_ROOT=./custom-data\n')
        for name, service in services.items():
            self.assertNotIn('network_mode', service)
            self.assertFalse(service.get('privileged'))
            self.assertNotIn('docker.sock', json.dumps(service))
            self.assertNotIn('depends_on', service)
            if name != 'ollama':
                self.assertEqual(service['build']['target'], name)
                self.assertFalse(service['build'].get('pull'))
            mounts = {Path(m['source']).relative_to(ROOT / 'custom-data').as_posix():
                      m.get('read_only', False) for m in service['volumes']}
            self.assertEqual(mounts, {
                'panel': {'library': False, 'documents': True, 'software': True, 'state/panel': False,
                          'state/webui-static': False},
                'webui': {'webui': False, 'state/webui-static': False},
                'kiwix': {'library': True}, 'ollama': {'models': False},
            }[name])
        web = services['webui']['environment']
        self.assertEqual(web['OFFLINE_MODE'], 'True')
        self.assertEqual(web['RAG_EMBEDDING_MODEL_AUTO_UPDATE'], 'False')

    def test_service_identity(self):
        for uid, gid, settings in [('1000', '1000', ''), ('1234', '4321', 'APP_UID=1234\nAPP_GID=4321\n')]:
            services = render(settings=settings)
            for name in ('panel', 'webui'):
                service = services[name]
                env = service['environment']
                self.assertEqual((env['APP_UID'], env['APP_GID']), (uid, gid))
                targets = {v['target'] for v in service['volumes'] if not v.get('read_only')}
                self.assertEqual(targets, {'/data/state', '/data/library', env['WEBUI_STATIC_DIR']}
                                 if name == 'panel' else {'/data/webui', '/data/static'})
            self.assertEqual(services['kiwix']['user'], f'{uid}:{gid}')
            self.assertEqual(services['webui']['working_dir'], '/data/webui')
            self.assertNotIn('user', services['ollama'])

    def test_entrypoint_writable_home_and_reused_mount(self):
        script = ROOT / 'docker/entrypoint.py'
        self.assertTrue(script.is_file())
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            state = Path(directory) / 'state'
            state.mkdir()
            original = state.stat()
            # Relative paths remain traversable after dropping privileges in private checkouts.
            cmd = [sys.executable, '-B', '-c',
                   'import runpy,sys; runpy.run_path(sys.argv[1])["launch"]('
                   '[sys.argv[2]], [sys.executable, "-c", sys.argv[3]])',
                   str(script), 'state',
                   'import os,pathlib; pathlib.Path.home().joinpath("cache").touch(); '
                   'print(os.getuid(), os.getgid())']
            uid, gid = os.getuid() or 1000, os.getgid() or 1000
            env = dict(APP_UID=str(uid), APP_GID=str(gid), TMPDIR='.')
            if os.getuid() == 0:
                os.chown(directory, uid, gid)
            for _ in range(2):
                result = subprocess.run(cmd, cwd=directory, env=env, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), f'{uid} {gid}')
                self.assertEqual(state.stat().st_uid, uid)
                (state / 'keep').touch()
            state.chmod(0o555)
            try:
                result = subprocess.run(cmd, cwd=directory, env=env, capture_output=True, text=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('state', result.stderr)
                self.assertIn('APP_UID', result.stderr)
                self.assertEqual((state / 'keep').stat().st_uid, original.st_uid)
            finally:
                state.chmod(0o700)

    def test_kiwix_rejects_root_override(self):
        module = runpy.run_path(str(ROOT / 'docker/kiwix.py'))
        self.assertIn('check_user', module)
        for uid, gid in [(0, 1000), (1000, 0)]:
            with self.assertRaisesRegex(SystemExit, 'APP_UID'):
                module['check_user'](uid, gid)
        module['check_user'](1000, 1000)

    def test_reject_root_identity(self):
        script = ROOT / 'docker/entrypoint.py'
        self.assertTrue(script.is_file())
        identity = runpy.run_path(str(script))['identity']
        for value in ('0', '-1', 'root', '4294967295'):
            with self.assertRaisesRegex(SystemExit, 'APP_UID'):
                identity('APP_UID', value)

    def test_build_inputs(self):
        recipe = (ROOT / 'docker/Dockerfile').read_text()
        self.assertIn('FROM ubuntu@sha256:a8417def3fc37c2d8cf513fe69ef871d415a45a27847779fae461c5047710edd', recipe)
        self.assertNotIn('# syntax=', recipe)
        self.assertNotIn('COPY --chmod', recipe)
        self.assertIn('kiwix-tools=3.7.0', recipe)
        self.assertRegex(recipe, r'uv==\d+\.\d+\.\d+')
        self.assertIn('uv python install 3.11', recipe)
        self.assertIn('uv tool install', recipe)
        self.assertIn('open-webui==0.14.3', recipe)
        self.assertNotIn('--index https://download.pytorch.org', recipe)
        self.assertIn('torch-2.9.1%2Bcpu-cp311-cp311-manylinux_2_28_x86_64.whl#sha256=', recipe)
        rules = (ROOT / '.dockerignore').read_text().splitlines()
        self.assertEqual(rules[0], '**')
        self.assertNotIn('!.env', rules)
        self.assertNotIn('!data', rules)

    def test_webui_launcher(self):
        recipe = (ROOT / 'docker/Dockerfile').read_text().split('FROM base AS webui')[-1]
        self.assertEqual(recipe.splitlines()[-2:], [
            'ENTRYPOINT ["python3", "-I", "/app/entrypoint.py", "webui"]',
            'CMD ["/opt/tools/open-webui/bin/python", "-I", "/app/webui.py"]',
        ])
        late_layers = recipe.split('RUN chmod -R a+rX /app /opt/tools /opt/python')[-1]
        inputs = [src for line in late_layers.splitlines() if line.startswith('COPY ')
                  for src in line.split()[1:-1] if not src.startswith('--')]
        self.assertIn('docker/webui.py', inputs)
        self.assertIn('!docker/webui.py', (ROOT / '.dockerignore').read_text().splitlines())
        env = render()['webui']['environment']
        self.assertEqual(env['WEBUI_AUTH'], 'False')
        self.assertEqual(env['DATA_DIR'], '/data/webui')
        self.assertNotIn('WEBUI_SECRET_KEY', env)

        # Check startup order without importing the server or creating signing material.
        tree = ast.parse((ROOT / 'docker/webui.py').read_text())
        statements = [ast.unparse(node) for node in tree.body]
        main = statements.index('from open_webui.main import app')
        self.assertEqual(statements[:main + 1], [
            'import os', 'import secrets', 'import uvicorn',
            "os.environ['FROM_INIT_PY'] = 'true'",
            'from open_webui import env',
            'env.WEBUI_SECRET_KEY = secrets.token_urlsafe(48)',
            'env.OAUTH_SESSION_TOKEN_ENCRYPTION_KEY = env.WEBUI_SECRET_KEY',
            'env.OAUTH_CLIENT_INFO_ENCRYPTION_KEY = env.WEBUI_SECRET_KEY',
            'from open_webui.main import app',
        ])
        self.assertEqual(statements[-1], "uvicorn.run(app, host='0.0.0.0', port=8080, workers=1)")

        # Run only the steps between WebUI's static reset and serving requests.
        startup = ast.unparse(tree.body[main + 1:-1])
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            folder = Path(directory)
            for src in inputs:
                shutil.copy(ROOT / src, folder)
            script = folder / 'startup.py'
            script.write_text('import os\n' + startup)
            loader = folder / 'loader.js'

            def restore(port):
                return subprocess.run([sys.executable, '-I', '-B', str(script)],
                                      env=dict(STATIC_DIR=directory, LIBRARY_PORT=port),
                                      text=True, capture_output=True)

            for base, port in [('', '8090'), ('frontend();', '18090'), (None, '18090')]:
                if base is not None:
                    loader.write_text(base)
                result = restore(port)
                self.assertEqual(result.returncode, 0, result.stderr)
                content = loader.read_text()
                self.assertIn(f'http://localhost:{port}/', content)
                self.assertEqual(content.count('/* >>> LocalLLM sidebar link >>> */'), 1)
                if port == '18090':
                    self.assertTrue(content.startswith('frontend();'))
            for port in ('0', '65536', '8090/path'):
                result = restore(port)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn('LIBRARY_PORT', result.stderr)
                self.assertEqual(loader.read_text(), content)

    def test_empty_library(self):
        serve_command = runpy.run_path(str(ROOT / 'docker/kiwix.py'))['serve_command']
        with tempfile.TemporaryDirectory(dir=ROOT / 'tests') as directory:
            folder = Path(directory)
            (folder / 'unfinished.zim.part').touch()
            (folder / 'directory.zim').mkdir()
            self.assertIsNone(serve_command(folder))
            book = folder / 'example book.zim'
            book.touch()
            self.assertEqual(serve_command(folder), ['kiwix-serve', '--port', '8090', str(book)])
