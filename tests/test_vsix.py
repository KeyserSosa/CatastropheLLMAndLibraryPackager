import tempfile
import unittest
import zipfile
from pathlib import Path

from software import manage


class VsixTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=Path(__file__).parent)
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.dest = self.root / "cached.vsix"
        self.dest.write_bytes(b"previous")
        self.universal = self.root / "universal"
        self.manifest = (
            '<PackageManifest xmlns="http://schemas.microsoft.com/developer/vsx-schema/2011">'
            '<Metadata><Identity Id="platformio-ide" Publisher="platformio" Version="1.0.0"/>'
            '</Metadata></PackageManifest>'
        )
        self.package = '{"name":"platformio-ide","publisher":"platformio"}'
        self.write_vsix(self.universal, self.manifest, self.package)

    def write_vsix(self, path, manifest, package):
        with zipfile.ZipFile(path, "w") as archive:
            archive.writestr("extension.vsixmanifest", manifest)
            archive.writestr("extension/package.json", package)

    def fetch(self, *paths):
        return manage.fetch_vsix([path.as_uri() for path in paths], self.dest,
                                 "platformio", "platformio-ide")

    def test_invalid_manifest_preserves_cache(self):
        for manifest in ("<broken", "<PackageManifest/>",
                         self.manifest.replace("PackageManifest", "Other"),
                         self.manifest.replace("platformio-ide", "other")):
            with self.subTest(manifest=manifest):
                self.write_vsix(self.universal, manifest, self.package)
                self.assertFalse(self.fetch(self.universal))
                self.assertEqual(self.dest.read_bytes(), b"previous")

    def test_wrong_extension_uses_universal(self):
        target = self.root / "target"
        other = self.package.replace("platformio", "other")
        for manifest in (self.manifest, self.manifest.replace("platformio", "other")):
            with self.subTest(manifest=manifest):
                self.write_vsix(target, manifest, other)
                self.assertTrue(self.fetch(target, self.universal))
                self.assertEqual(self.dest.read_bytes(), self.universal.read_bytes())

    def test_marketplace_tries_target_then_universal(self):
        base = ("https://marketplace.visualstudio.com/_apis/public/gallery/publishers/"
                "platformio/vsextensions/platformio-ide/latest/vspackage")
        self.assertEqual(list(manage.marketplace_urls("platformio", "platformio-ide", "linux-x64")),
                         [base + "?targetPlatform=linux-x64", base])

    def test_missing_target_uses_universal(self):
        missing = self.root / "missing"
        self.assertTrue(self.fetch(missing, self.universal))
        self.assertEqual(self.dest.read_bytes(), self.universal.read_bytes())

    def test_invalid_target_uses_universal(self):
        target = self.root / "target"
        target.write_bytes(b"PK truncated")
        self.assertTrue(self.fetch(target, self.universal))
        self.assertEqual(self.dest.read_bytes(), self.universal.read_bytes())

    def test_invalid_downloads_preserve_cache(self):
        html = self.root / "error"
        html.write_bytes(b"<html>Error</html>")
        other = self.root / "other.zip"
        with zipfile.ZipFile(other, "w") as archive:
            archive.writestr("extension/package.json", "{}")
        before = set(self.root.iterdir())
        self.assertFalse(self.fetch(other, html))
        self.assertEqual(self.dest.read_bytes(), b"previous")
        self.assertEqual(set(self.root.iterdir()), before)
