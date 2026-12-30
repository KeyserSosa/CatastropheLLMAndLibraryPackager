from contextlib import redirect_stdout
from io import StringIO
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from core import paths, share


class SharePrivacy(unittest.TestCase):
    def test_configured_root_before_service_directories_exist(self):
        with tempfile.TemporaryDirectory(dir='tests') as tmp, patch.dict(os.environ, DATA_ROOT='./custom'):
            root = Path(tmp) / 'checkout'
            output = Path(tmp) / 'share.zip'
            (root / 'custom').mkdir(parents=True)
            (root / 'custom/private.txt').touch()
            with patch.object(paths, 'ROOT', str(root)):
                share.make_share(str(output))
            with ZipFile(output) as archive:
                self.assertNotIn('LocalLLM/custom/private.txt', archive.namelist())

    def test_dotenv_root_before_service_directories_exist(self):
        cases = [('./nested/custom', 'nested/custom', False),
                 ("'./nested/my files' # local", 'nested/my files', True),
                 ('"./nested/my # files"  # local', 'nested/my # files', True),
                 ('./nested/my files  # local', 'nested/my files', True)]
        for value, folder, exported in cases:
            with self.subTest(value=value), tempfile.TemporaryDirectory(dir='tests') as tmp, patch.dict(os.environ):
                os.environ.pop('DATA_ROOT', None)
                root = Path(tmp) / 'checkout'
                output = Path(tmp) / 'share.zip'
                (root / folder).mkdir(parents=True)
                (root / folder / 'private.txt').touch()
                (root / 'nested/keep.txt').touch()
                if exported:
                    os.environ['DATA_ROOT'] = './other'
                    (root / 'other').mkdir()
                    (root / 'other/private.txt').touch()
                assignment = f'  export DATA_ROOT = {value}' if exported else f'DATA_ROOT={value}'
                (root / '.env').write_text(f'# DATA_ROOT=$UNKNOWN\nCHAT_PORT=13000\n{assignment}\n')
                with patch.object(paths, 'ROOT', str(root)):
                    self.assertEqual(share.make_share(str(output)), 0)
                with ZipFile(output) as archive:
                    self.assertCountEqual(archive.namelist(), ['LocalLLM/nested/keep.txt',
                                          'LocalLLM/allowed-folders.txt', 'LocalLLM/START HERE.txt'])

    def test_complex_dotenv_root_refuses_share_before_touching_output(self):
        for value in ('${PRIVATE}/custom', '"$PRIVATE/custom"', '$(PRIVATE)', "'PRIVATE", '"PRIVATE"junk'):
            with self.subTest(value=value), tempfile.TemporaryDirectory(dir='tests') as tmp:
                root = Path(tmp) / 'checkout'
                root.mkdir()
                (root / '.env').write_text(f'DATA_ROOT={value}\n')
                output = Path(tmp) / 'share.zip'
                output.write_bytes(b'original')
                with patch.object(paths, 'ROOT', str(root)), patch.dict(os.environ, DATA_ROOT='./other'):
                    with redirect_stdout(StringIO()) as report:
                        self.assertEqual(share.make_share(str(output)), 1)
                self.assertEqual(output.read_bytes(), b'original')
                message = report.getvalue()
                self.assertIn('DATA_ROOT', message)
                self.assertIn('.env', message)
                self.assertIn('literal', message)
                self.assertNotIn('PRIVATE', message)

    def test_archive_excludes_compose_roots_without_environment(self):
        with tempfile.TemporaryDirectory(dir='tests') as tmp, patch.dict(os.environ):
            os.environ.pop('DATA_ROOT', None)
            root = Path(tmp) / 'checkout'
            output = Path(tmp) / 'share.zip'
            useful = ['.env.example', 'compose.yaml', 'docker/Dockerfile', 'panel.sh',
                      'software/catalog.py', 'core/share.py', 'nested/keep.txt']
            private = ['.env', 'nested/.env', 'data/private.txt', 'webui/history.db']
            for marker in ('webui', 'state', 'models'):
                base = f'nested/.hidden/{marker}-root'
                private.extend([f'{base}/{marker}/.private', f'{base}/software/package',
                                f'{base}/documents/sample.txt', f'{base}/.metadata'])
            for marker in ('library', 'documents', 'software'):
                private.append(f'nested/partial-{marker}/{marker}/payload')
            for name in useful + private:
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(name)
            (root / 'start.sh').symlink_to('.env')
            (root / 'alias').symlink_to('data', target_is_directory=True)
            with patch.object(paths, 'ROOT', str(root)):
                share.make_share(str(output))
            with ZipFile(output) as archive:
                self.assertCountEqual(archive.namelist(), ['LocalLLM/' + name for name in
                                      useful + ['allowed-folders.txt', 'START HERE.txt']])
                for name in useful:
                    self.assertEqual(archive.read('LocalLLM/' + name), name.encode())
