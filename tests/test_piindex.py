import gzip
import lzma
import tempfile
import unittest
from pathlib import Path

from software import manage


class PiIndexTest(unittest.TestCase):
    def test_pi_repo_reads_debian_xz_and_raspberry_pi_gzip(self):
        with tempfile.TemporaryDirectory(dir=Path(__file__).parent) as tmp:
            repo = Path(tmp) / "repo"
            (repo / "pool").mkdir(parents=True)
            sources = []
            for base, suite, components, *options in manage.pi_apt_sources("trixie"):
                mirror = Path(tmp) / base.split("/")[2]
                index = mirror / "dists/trixie/main/binary-arm64"
                index.mkdir(parents=True)
                if base == "http://deb.debian.org/debian":
                    (index / "Packages.xz").write_bytes(lzma.compress(
                        b"Package: dep\nFilename: pool/dep.deb\nSize: 1\n"))
                else:
                    self.assertEqual(base, "http://archive.raspberrypi.com/debian")
                    (index / "Packages.gz").write_bytes(gzip.compress(
                        b"Package: pi\nDepends: dep\nFilename: pool/pi.deb\nSize: 1\n"))
                sources.append((mirror.as_uri(), suite, components, *options))

            for name in ("pi.deb", "dep.deb"):
                (repo / "pool" / name).write_bytes(b"x")
            self.assertEqual(manage.build_apt_repo(sources, "arm64", ["pi"], repo, ""), [])
            packages = (repo / "Packages").read_text()
            self.assertIn("Package: dep", packages)
            self.assertIn("Package: pi", packages)
