import io
import os
from pathlib import Path
import platform
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest.mock import patch
from zipfile import ZipFile

from software import manage


def wheel(folder, name, requires=''):
    path = folder / f'{name}-1-py3-none-any.whl'
    info = f'{name}-1.dist-info'
    with ZipFile(path, 'w') as z:
        z.writestr(f'{info}/METADATA', f'Metadata-Version: 2.1\nName: {name}\nVersion: 1\n{requires}')
        z.writestr(f'{info}/WHEEL', 'Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n')
        z.writestr(f'{info}/RECORD', ''.join(f'{p},,\n' for p in z.namelist() + [f'{info}/RECORD']))
    return path.name


class NativeWheels(unittest.TestCase):
    def test_linux_targets_match_runtimes(self):
        self.assertIn(('Linux PC', ['3.11', '3.12', '3.13'], manage.PC_TAGS), manage.PY_TARGETS)

    def test_relocate_only_internal_minor_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'pythons'
            root.mkdir()
            alias = root / 'cpython-3.11-linux-x86_64-gnu'
            target = root / 'cpython-3.11.9-linux-x86_64-gnu'
            target.mkdir()
            alias.symlink_to(target)
            outside = root / 'cpython-3.12-linux-x86_64-gnu'
            outside.symlink_to(Path(tmp))
            manage.relocate_python_links(root)
            self.assertEqual(alias.readlink(), Path(target.name))
            self.assertEqual(outside.readlink(), Path(tmp))

    def test_missing_standalone_does_not_use_host(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(manage, 'PYTHONS', tmp):
            self.assertIn('python-runtimes', manage.fetch_native_wheels('3.11', ['fixture']))

    @unittest.skipUnless(sys.platform == 'linux' and platform.machine() == 'x86_64', 'Linux PC only')
    def test_offline_install_requires_transitive_wheel(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as log:
            source = Path(tmp) / 'source'
            source.mkdir()
            dest = Path(tmp) / 'wheels'
            dest.mkdir()
            app = wheel(source, 'fixtureapp', 'Requires-Dist: fixturedep\n')
            dep = wheel(source, 'fixturedep')
            requirements = manage.wheel_requirements(['fixtureapp', 'rpi-lgpio'])
            self.assertIn('rpi-lgpio;', '\n'.join(requirements))
            with patch.dict(manage.ENV, PIP_NO_INDEX='1', PIP_FIND_LINKS=str(source),
                            PIP_CONFIG_FILE=os.devnull, PIP_NO_CACHE_DIR='1'):
                error = manage.build_native_wheels(sys.executable, requirements, dest)
                self.assertIsNone(error, log.getvalue())
                self.assertEqual(sorted(p.name for p in dest.iterdir()), sorted([app, dep]))
                self.assertIn('No broken requirements found', log.getvalue())
                (dest / dep).unlink()
                self.assertTrue(manage.verify_native_wheels(sys.executable, requirements, dest))
                self.assertIn('No matching distribution found for fixturedep', log.getvalue())
