import contextlib
import hashlib
import io
import os
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch

from core import library, paths


def archive(payload=b'content', magic=b'ZIM\x04', offset=None):
    header = magic + struct.pack('<HH', 6, 1) + bytes(64)
    body = header + struct.pack('<Q', 80 + len(payload) if offset is None else offset) + payload
    return body + hashlib.md5(body, usedforsecurity=False).digest()


class Provision(unittest.TestCase):
    def setUp(self):
        stack = contextlib.ExitStack()
        self.addCleanup(stack.close)
        root = Path(stack.enter_context(tempfile.TemporaryDirectory(dir='tests'))).resolve()
        self.lib = root / 'library'
        self.lib.mkdir()
        self.source = root / 'books'
        self.source.mkdir()
        self.selection = root / 'items'
        self.name = 'book_2026-01.zim'
        stack.enter_context(patch.dict(os.environ, LOCALLLM_COMPOSE='1'))
        stack.enter_context(patch.multiple(paths, LIB=str(self.lib), LOGS=str(root / 'logs')))
        stack.enter_context(patch.multiple(library, BASE=root.as_uri(), UPDATED_FLAG=str(root / 'updated')))

    def provision(self, items='books|book_'):
        self.selection.write_text(items)
        with contextlib.redirect_stdout(io.StringIO()) as output:
            result = library.download(str(self.selection))
        return result, output.getvalue()

    def test_existing_fallback_skips_upgrade(self):
        old = self.lib / 'small_2025-01.zim'
        old.write_bytes(b'keep')
        (self.source / self.name).write_bytes(archive())
        result, log = self.provision('books|book_,small_')
        self.assertEqual(result, 0, log)
        self.assertEqual(list(self.lib.iterdir()), [old])
        self.assertEqual(old.read_bytes(), b'keep')

    def test_only_complete_checked_archives_are_published(self):
        bad = [b'html', archive(magic=b'junk'), archive(offset=79), archive(offset=2**60),
               archive()[:-1], archive()[:-16] + bytes(16)]
        items = ['books|bad%d_' % i for i in range(len(bad))]
        for i, data in enumerate(bad):
            (self.source / f'bad{i}_2026-01.zim').write_bytes(data)
        good = archive(b'a' * (2**20 + 10))
        (self.source / self.name).write_bytes(good)
        result, log = self.provision('\n'.join(items + ['books|book_']))
        self.assertEqual(result, 1, log)
        self.assertEqual(list(self.lib.glob('*.zim')), [self.lib / self.name])
        self.assertEqual((self.lib / self.name).read_bytes(), good)
        self.assertIn('retry', log.lower())
        for i in range(len(bad)):
            self.assertIn(f'!! bad{i}_', log)

    def test_resume_existing_partial(self):
        data = archive()
        (self.source / self.name).write_bytes(data)
        part = self.lib / (self.name + '.part')
        part.write_bytes(data[:25])
        result, log = self.provision()
        self.assertEqual(result, 0, log)
        self.assertEqual((self.lib / self.name).read_bytes(), data)
        self.assertFalse(part.exists())

    def test_existing_version_needs_no_listing(self):
        old = self.lib / 'book_2025-01.zim'
        old.write_bytes(b'keep')
        result, log = self.provision()
        self.assertEqual(result, 0, log)
        self.assertEqual(old.read_bytes(), b'keep')

    def test_symlink_destination(self):
        dest = self.lib / self.name
        dest.symlink_to(self.source / 'missing')
        (self.source / self.name).write_bytes(archive())
        result, log = self.provision()
        self.assertEqual(result, 1, log)
        self.assertTrue(dest.is_symlink())

    def test_unsafe_paths(self):
        (self.source / self.name).write_bytes(archive())
        target = self.source / 'untouched'
        target.touch()
        (self.lib / (self.name + '.part')).symlink_to(target)
        result, log = self.provision()
        self.assertEqual(result, 1, log)
        self.assertEqual(target.read_bytes(), b'')
        self.assertFalse((self.lib / self.name).is_symlink())
        result, log = self.provision('books/../books|book_')
        self.assertEqual(result, 1, log)
        self.assertIn('unsafe', log.lower())
