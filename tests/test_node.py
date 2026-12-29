import importlib.util
import os
from pathlib import Path
import shutil
import sys
import tarfile
import tempfile
import unittest


@unittest.skipUnless(sys.platform.startswith('linux'), 'Linux Node distribution')
class HostNodeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        script = root / 'manage.py'
        shutil.copyfile(Path(__file__).resolve().parents[1] / 'software/manage.py', script)
        spec = importlib.util.spec_from_file_location('manage', script)
        self.manage = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(self.manage)
        # Reproduce a minimal system with tar but no external xz or npm.
        (root / 'tar').symlink_to(shutil.which('tar'))
        self.manage.ENV['PATH'] = str(root)
        self.host = root / 'node/host'
        self.host.mkdir(parents=True)
        (self.host / 'marker').write_text('keep')
        self.name = 'node-v22.0.0-linux-x64'
        self.archive = root / 'node' / (self.name + '.tar.xz')
        self.source = root / 'distribution'
        (self.source / 'bin').mkdir(parents=True)
        cli = self.source / 'lib/node_modules/npm/bin/npm-cli.js'
        cli.parent.mkdir(parents=True)
        cli.write_text('npm cli')
        cli.chmod(0o755)
        (self.source / 'bin/npm').symlink_to('../lib/node_modules/npm/bin/npm-cli.js')
        node = self.source / 'bin/node'
        node.write_text('node')
        node.chmod(0o755)

    def pack(self, name):
        with tarfile.open(self.archive, 'w:xz') as archive:
            archive.add(self.source, arcname=name)

    @unittest.skipUnless(hasattr(tarfile, 'data_filter'), 'requires safe extraction')
    def test_extracts_node_and_npm_link_without_xz(self):
        previous = self.prior_archive()
        self.pack(self.name)
        self.assertTrue(self.manage.ensure_host_node('v22.0.0'))
        self.assertEqual(previous.read_bytes(), b'previous')
        self.assertTrue(os.access(self.host / 'bin/node', os.X_OK))
        npm = self.host / 'bin/npm'
        self.assertTrue(npm.is_symlink())
        self.assertEqual(npm.read_text(), 'npm cli')

    def assert_rejected(self):
        self.assertFalse(self.manage.ensure_host_node('v22.0.0'))
        self.assertEqual((self.host / 'marker').read_text(), 'keep')
        self.assertCountEqual(self.host.parent.iterdir(), [self.archive, self.host])

    def test_malformed_archive(self):
        self.archive.write_bytes(b'not an archive')
        self.assert_rejected()

    def test_invalid_pax_path(self):
        with tarfile.open(self.archive, 'w:xz') as archive:
            archive.add(self.source, arcname=self.name)
            member = tarfile.TarInfo('invalid')
            member.pax_headers = {'path': f'{self.name}/bad\x00path'}
            archive.addfile(member)
        self.assert_rejected()

    def prior_archive(self):
        previous = self.host.parent / 'node-v20.0.0-linux-x64.tar.xz'
        previous.write_bytes(b'previous')
        return previous

    def serve_local_archive(self):
        download = self.source.parent / 'download.tar.xz'
        self.archive.rename(download)

        def fetch_local(url, dest):
            return shutil.copyfile(download, dest)

        self.manage.fetch_url = fetch_local

    def test_failed_downloaded_install_preserves_previous_archive(self):
        previous = self.prior_archive()
        self.archive.write_bytes(b'not an archive')
        self.serve_local_archive()
        self.assertFalse(self.manage.ensure_host_node('v22.0.0'))
        self.assertEqual((self.host / 'marker').read_text(), 'keep')
        self.assertTrue(previous.is_file())
        self.assertEqual(previous.read_bytes(), b'previous')
        self.assertFalse(self.archive.exists())

    @unittest.skipUnless(hasattr(tarfile, 'data_filter'), 'requires safe extraction')
    def test_retry_download_after_rejected_archive(self):
        self.archive.write_bytes(b'not an archive')
        self.serve_local_archive()
        self.assertFalse(self.manage.ensure_host_node('v22.0.0'))
        with tarfile.open(self.source.parent / 'download.tar.xz', 'w:xz') as archive:
            archive.add(self.source, arcname=self.name)
        self.assertTrue(self.manage.ensure_host_node('v22.0.0'))
        self.assertTrue(self.archive.is_file())

    def check_bundle_rejects_bad_host_download(self):
        previous = self.prior_archive()
        self.archive.write_bytes(b'not an archive')
        self.serve_local_archive()
        self.manage._node_lts = lambda: 'v22.0.0'
        self.manage.say = lambda message: None
        self.assertTrue(self.manage.fetch_node({}, {}))
        self.assertFalse(self.archive.exists())
        self.assertEqual(previous.read_bytes(), b'previous')
        self.assertEqual((self.host / 'marker').read_text(), 'keep')

    def test_bundle_does_not_cache_rejected_host_download(self):
        self.check_bundle_rejects_bad_host_download()

    def test_bundle_validates_download_even_with_existing_npm(self):
        (self.host / 'bin').mkdir()
        (self.host / 'bin/npm').write_text('existing')
        self.check_bundle_rejects_bad_host_download()

    @unittest.skipUnless(hasattr(tarfile, 'data_filter'), 'requires safe extraction')
    def test_only_fresh_successful_download_prunes_previous_archive(self):
        previous = self.prior_archive()
        self.pack(self.name)
        self.serve_local_archive()
        self.assertTrue(self.manage.ensure_host_node('v22.0.0'))
        self.assertFalse(previous.exists())
        self.assertTrue(self.archive.is_file())

    @unittest.skipUnless(hasattr(tarfile, 'data_filter'), 'requires safe extraction')
    def test_cache_publication_failure_leaves_runtime_untouched(self):
        previous = self.prior_archive()
        self.pack(self.name)
        self.serve_local_archive()
        fetch = self.manage.fetch_url

        def obstruct_publication(url, dest):
            self.archive.mkdir()  # A file cannot replace a directory.
            return fetch(url, dest)

        self.manage.fetch_url = obstruct_publication
        installed = self.manage.ensure_host_node('v22.0.0')
        self.assertEqual((self.host / 'marker').read_text(), 'keep')
        self.assertEqual(previous.read_bytes(), b'previous')
        self.assertFalse(installed)

    def test_missing_hard_link_target(self):
        with tarfile.open(self.archive, 'w:xz') as archive:
            archive.add(self.source, arcname=self.name)
            link = tarfile.TarInfo(f'{self.name}/lib/alias')
            link.type = tarfile.LNKTYPE
            link.linkname = f'{self.name}/lib/missing'
            archive.addfile(link)
        self.assert_rejected()

    def test_nested_link_to_distribution_parent(self):
        (self.source / 'lib/escape').symlink_to('../..')
        self.pack(self.name)
        self.assert_rejected()

    def test_wrong_distribution(self):
        self.pack('node-v22.0.0-linux-arm64')
        self.assert_rejected()

    def test_missing_node(self):
        (self.source / 'bin/node').unlink()
        self.pack(self.name)
        self.assert_rejected()

    def test_rejects_npm_link_that_breaks_when_distribution_is_renamed(self):
        npm = self.source / 'bin/npm'
        npm.unlink()
        npm.symlink_to(f'../../{self.name}/lib/node_modules/npm/bin/npm-cli.js')
        self.pack(self.name)
        self.assert_rejected()

    def test_escaping_link(self):
        (self.source / 'escape').symlink_to('../../outside')
        self.pack(self.name)
        self.assert_rejected()
