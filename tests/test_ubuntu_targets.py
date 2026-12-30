from contextlib import redirect_stdout
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from core.share import _skip
from software import manage


class UbuntuTargets(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.sw = self.root / "software"
        self.sw.mkdir()
        shutil.copy(manage.__file__, self.sw)
        shutil.copy(manage.CATALOG, self.root)

    def cli(self, target, *args):
        env = os.environ.copy()
        env.pop("LOCALLLM_UBUNTU_TARGET", None)
        if target is not None:
            env["LOCALLLM_UBUNTU_TARGET"] = target
        return subprocess.run([sys.executable, "-B", self.sw / "manage.py", *args],
                              env=env, capture_output=True, text=True)

    @unittest.skipUnless(manage.IS_LINUX, "Linux catalog")
    def test_status_and_removal(self):
        manifest = self.sw / "manifest.json"
        manifest.write_text(json.dumps({"postgres@linux": {"bytes": 1},
                                        "postgres@linux-24.04-amd64": {"bytes": 2},
                                        "postgres@linux-26.04-amd64": {"bytes": 3}}))
        for target, version, size in [(None, 16, 2), ("26.04", 18, 3)]:
            items = {i["id"]: i for i in json.loads(self.cli(target, "status").stdout)["items"]}
            self.assertEqual(items["postgres"]["bytes"], size)
            self.assertIn(f"Ubuntu {target or '24.04'} amd64", items["postgres"]["desc"])
            self.assertNotIn("PostgreSQL 17 with", items["postgres"]["desc"])
            self.assertEqual(items["arduino-ide"]["linux"], manage.item_by_id("arduino-ide")["linux"])
            self.assertEqual(items["postgres"]["linux"]["apt"], [
                "postgresql", f"postgresql-{version}-postgis-3", f"postgresql-{version}-pgvector"])
            for key, missing, available in [
                ("arduino-cli", "picotool", ["avrdude", "dfu-util", "stlink-tools", "openocd"]),
                ("cad-apps", "freecad", ["openscad", "librecad"])]:
                self.assertEqual(items[key]["linux"]["apt"], available)
                self.assertIn(missing + " unavailable", items[key]["desc"].lower())
        for folder in ("ubuntu/24.04-amd64", "ubuntu/26.04-amd64", "apps"):
            (self.sw / folder / "arduino-cli").mkdir(parents=True)
        result = self.cli("26.04", "remove", "arduino-cli", "postgres")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("picotool unavailable", result.stdout.lower())
        self.assertFalse((self.sw / "ubuntu/26.04-amd64/arduino-cli").exists())
        self.assertTrue((self.sw / "ubuntu/24.04-amd64/arduino-cli").exists())
        self.assertTrue((self.sw / "apps/arduino-cli").exists())
        self.assertEqual(set(json.loads(manifest.read_text())), {"postgres@linux", "postgres@linux-24.04-amd64"})

    @unittest.skipUnless(manage.IS_LINUX, "Linux catalog")
    def test_partial_bundle_keeps_shared_apps(self):
        # GitHub downloads can succeed even if that release's APT solve failed.
        (self.sw / "manifest.json").write_text(json.dumps({"db-small@linux-26.04-amd64": {"ok": False}}))
        app = self.sw / "apps/db-small/duckdb"
        app.parent.mkdir(parents=True)
        app.touch()
        result = self.cli("24.04", "remove", "db-small")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(app.exists())
        result = self.cli("26.04", "remove", "db-small")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertFalse(app.exists())

    @unittest.skipUnless(manage.IS_LINUX, "Linux catalog")
    def test_invalid_selection_fails_before_remove(self):
        app = self.sw / "apps/arduino-ide/ide.AppImage"
        app.parent.mkdir(parents=True)
        app.write_bytes(b"working")
        manifest = self.sw / "manifest.json"
        original = json.dumps({"arduino-ide@linux": {"ok": True}})
        manifest.write_text(original)
        result = self.cli("22.04", "remove", "arduino-ide", "postgres")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("unsupported", result.stdout.lower())
        self.assertTrue(app.exists())
        self.assertEqual(app.read_bytes(), b"working")
        self.assertEqual(manifest.read_text(), original)

    @unittest.skipUnless(manage.IS_LINUX, "Linux catalog")
    def test_mixed_install_preflights_every_apt_bundle(self):
        app = self.sw / "apps/vscode/code.deb"
        app.parent.mkdir(parents=True)
        app.touch()
        repo = self.sw / "ubuntu/24.04-amd64"
        for bundle in ("postgres", "cad-apps"):
            (repo / bundle).mkdir(parents=True)
        (repo / "postgres/target").write_text("24.04-amd64\n")
        (repo / "cad-apps/target").write_text("26.04-amd64\n")
        for target, arch, expected in [
            ("22.04", "amd64", "unsupported Ubuntu target"),
            ("26.04", "amd64", "must match destination"),
            ("24.04", "arm64", "unsupported destination"),
            ("24.04", "amd64", "mismatched Ubuntu repository"),
        ]:
            ids = ["vscode", "postgres"]
            if target == "24.04" and arch == "amd64":
                ids.append("cad-apps")
            with (
                self.subTest(target=target, arch=arch),
                patch.dict(os.environ, {"LOCALLLM_UBUNTU_TARGET": target}),
                patch.object(sys, "argv", ["manage.py", "install", *ids]),
                patch.object(manage, "APPS", self.sw / "apps"),
                patch.object(manage, "UBUNTU", self.sw / "ubuntu"),
                patch.object(Path, "read_text", return_value="ID=ubuntu\nVERSION_ID=24.04\n"),
                patch.object(subprocess, "check_output", return_value=arch + "\n"),
                patch.object(subprocess, "Popen", side_effect=AssertionError("installer launched")),
                redirect_stdout(io.StringIO()) as output,
            ):
                self.assertEqual(manage.main(), 1)
                self.assertIn(expected, output.getvalue())
                self.assertNotIn("== installing", output.getvalue())

    def test_shared_apps_publish_only_after_complete_refresh(self):
        apps = self.sw / "apps/arduino-cli"
        apps.mkdir(parents=True)
        (apps / "previous.zip").write_bytes(b"working")
        (apps / "cli.zip").write_bytes(b"original")
        source = self.root / "replacement.zip"
        source.write_bytes(b"replacement")
        missing = self.root / "missing.zip"
        script = """
import json, manage, sys
item = {"id": "arduino-cli", "linux": {"files": json.loads(sys.argv[1])}}
print(json.dumps(manage.fetch_linux(item, {})))
"""
        files = {"cli.zip": source.as_uri(), "extra.zip": missing.as_uri()}
        for success in (False, True):
            with self.subTest(success=success):
                if success:
                    missing.write_bytes(b"extra")
                result = subprocess.run([sys.executable, "-B", "-c", script, json.dumps(files)],
                                        cwd=self.sw, capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout.splitlines()[-1]),
                                 [] if success else ["download failed: extra.zip"])
                if success:
                    self.assertEqual(result.stderr, "")
                else:
                    self.assertIn("missing.zip", result.stderr)
                expected = ({"cli.zip": b"replacement", "extra.zip": b"extra"} if success else
                            {"cli.zip": b"original", "previous.zip": b"working"})
                self.assertEqual({p.name: p.read_bytes() for p in apps.iterdir()}, expected)

    def test_destination(self):
        for distro, release, arch, requested in [
            ("ubuntu", "24.04", "amd64", "26.04"), ("debian", "24.04", "amd64", None),
            ("ubuntu", "22.04", "amd64", None), ("ubuntu", "26.04", "arm64", None),
            ("ubuntu", "26.04", "amd64", None), ("ubuntu", "24.04", "amd64", "24.04")]:
            info = f'ID={distro}\nVERSION_ID="{release}"\n'
            if distro == "ubuntu" and release in ("24.04", "26.04") and arch == "amd64" and requested in (None, release):
                self.assertEqual(manage.destination_release(info, arch, requested), release)
            else:
                with self.assertRaises(ValueError):
                    manage.destination_release(info, arch, requested)

    def test_sources_and_share(self):
        for release, suite in [("24.04", "noble"), ("26.04", "resolute")]:
            archive = manage.UbuntuArchive(release=release)
            self.addCleanup(archive.close)
            sources = (archive.root / "etc/sources.list").read_text()
            self.assertEqual(sources.count(" " + suite), 3)
            self.assertTrue(_skip(f"software/ubuntu/{release}-amd64/postgres/Packages"))
        self.assertTrue(_skip("software/apps/db-small/file"))
        self.assertFalse(_skip("software/manage.py"))
