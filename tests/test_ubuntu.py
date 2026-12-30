from contextlib import redirect_stdout
import gzip
import io
import sys
import hashlib
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch

from software import manage


@unittest.skipUnless(shutil.which("apt-get") and shutil.which("dpkg-deb"), "requires native APT")
class UbuntuArchive(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "source"
        self.source.mkdir()
        self.repo = self.root / "bundle"
        self.package("gcc-14-base", "Priority: required")
        self.package("libc6", "Pre-Depends: gcc-14-base (= 2)")
        self.package("example", "Depends: libc6 (= 2)")
        self.package("broken", "Depends: libc6 (= 3)")
        self.archive = manage.UbuntuArchive(local_source=self.source)
        self.addCleanup(self.archive.close)

    def package(self, name, fields):
        tree = self.root / name
        (tree / "DEBIAN").mkdir(parents=True, mode=0o755)
        (tree / "DEBIAN").chmod(0o755)
        control = (f"Package: {name}\nVersion: 2\nArchitecture: amd64\n"
                   f"Maintainer: Test <test@example.org>\nDescription: fixture\n{fields}\n")
        (tree / "DEBIAN/control").write_text(control)
        deb = self.source / f"{name}_2_amd64.deb"
        subprocess.run(["dpkg-deb", "--root-owner-group", "--build", tree, deb], check=True, stdout=subprocess.PIPE)
        with (self.source / "Packages").open("a") as index:
            index.write(f"{control}Filename: {deb.name}\nSize: {deb.stat().st_size}\n"
                        f"MD5sum: {hashlib.md5(deb.read_bytes(), usedforsecurity=False).hexdigest()}\n"
                        f"SHA256: {hashlib.sha256(deb.read_bytes()).hexdigest()}\n\n")

    def test_essential_reverse_dependency_can_upgrade_offline(self):
        self.package("base-tool", "Essential: yes\nPre-Depends: libc6 (= 2)")
        self.assertEqual([], self.archive.build(["example"], self.repo, "help"))
        offline = manage.UbuntuArchive(local_source=self.repo)
        self.addCleanup(offline.close)
        (offline.root / "state/status").write_text(
            "Package: libc6\nStatus: install ok installed\nArchitecture: amd64\nVersion: 1\n\n"
            "Package: base-tool\nStatus: install ok installed\nArchitecture: amd64\nVersion: 1\n"
            "Essential: yes\nPre-Depends: libc6 (= 1)\n\n")
        offline.apt("update")
        plan = offline.apt("-s", "--no-remove", "install", "example")
        self.assertIn("Inst base-tool [1] (2 ", plan)

    def test_offline_update_skips_translations(self):
        self.assertEqual([], self.archive.build(["example"], self.repo, "help"))
        offline = manage.UbuntuArchive(local_source=self.repo)
        self.addCleanup(offline.close)
        config = offline.root / "apt.conf"
        config.write_text(config.read_text().replace('Languages "none"', 'Languages "en"'))

        results = {}

        def simulate(command):
            self.assertEqual(command[0], "apt-get")
            if "update" in command:
                results["update"] = offline.apt(*command[1:])
            else:
                results["request"] = command[command.index("install") + 1:]
                results["plan"] = offline.apt("-s", *command[1:])
            return 0

        with patch.object(manage, "sudo", simulate):
            self.assertEqual(0, manage.install_apt_repo(self.repo, ["example"]))
        self.assertNotIn("Translation-en", results["update"])
        self.assertEqual([arg for arg in results["request"] if not arg.startswith("-")], ["example"])
        self.assertIn("Inst example", results["plan"])

    def test_exact_base_closure_and_reuse(self):
        self.assertEqual([], self.archive.build(["example"], self.repo, "help"))
        index = (self.repo / "Packages").read_bytes()
        self.assertEqual(gzip.decompress((self.repo / "Packages.gz").read_bytes()), index)
        self.assertEqual(index.count(b"Package: "), 3)
        for name in ("example", "libc6", "gcc-14-base"):
            filename = f"pool/{name}_2_amd64.deb"
            digest = hashlib.sha256((self.repo / filename).read_bytes()).hexdigest()
            self.assertIn(f"Filename: {filename}\n".encode(), index)
            self.assertIn(f"SHA256: {digest}\n".encode(), index)
        # APT can symlink a file repository's index. Withdraw the artifact, not the index.
        (self.source / "gcc-14-base_2_amd64.deb").rename(self.root / "unavailable")
        other = self.root / "other"
        self.assertEqual([], self.archive.build(["gcc-14-base"], other, "help"))
        self.assertEqual([p.name for p in (other / "pool").iterdir()], ["gcc-14-base_2_amd64.deb"])

    def test_fetch_linux_rechecks_cached_bytes_on_refresh(self):
        item = {"id": "bundle", "title": "Example", "linux": {"apt": ["example"]}}
        with patch.multiple(manage, UBUNTU=str(self.root), APPS=str(self.root / "apps"),
                            _ubuntu_archive=self.archive):
            record = {}
            self.assertEqual([], manage.fetch_linux(item, record))
            self.assertGreater(record["bytes"], 0)
            deb = self.root / f"{self.archive.release}-amd64/bundle/pool/example_2_amd64.deb"
            original = deb.read_bytes()
            cached = self.archive.root / hashlib.sha256(original).hexdigest()
            cached.write_bytes(b"x" * len(original))
            errors = manage.fetch_linux(item, record)
            self.assertIn("checksum mismatch", errors[0])
            self.assertEqual(deb.read_bytes(), original)

    def test_repo_marker(self):
        self.assertEqual([], self.archive.build(["example"], self.repo, "help"))
        manage.validate_repo(self.repo, self.archive.release)
        marker = self.repo / "target"
        for invalid in ("22.04-amd64", self.archive.release + "-arm64"):
            marker.write_text(invalid)
            with self.assertRaises(ValueError):
                manage.validate_repo(self.repo, self.archive.release)
        marker.unlink()
        with self.assertRaises(ValueError):
            manage.validate_repo(self.repo, self.archive.release)

    def test_published_index_can_solve_offline(self):
        self.assertEqual([], self.archive.build(["example"], self.repo, "help"))
        offline = manage.UbuntuArchive(local_source=self.repo)
        self.addCleanup(offline.close)
        self.assertEqual([], offline.build(["example"], self.root / "offline", "help"))

    def test_no_host_or_regex_fallback_for_missing_root(self):
        for name in ("dpkg", "libc.", "example-"):
            with self.subTest(name=name):
                self.assertTrue(self.archive.build(["gcc-14-base", name], self.repo, "help"))
                self.assertFalse(self.repo.exists())

    def test_publication_interruption_and_failed_rollback(self):
        # Audit hooks cannot be removed, so isolate each interruption in a child.
        script = """
import sys
from pathlib import Path
from software.manage import UbuntuArchive

source, repo = map(Path, sys.argv[1:3])
archive = UbuntuArchive(local_source=source)

def interrupt(event, args):
    if event == "os.rename" and args[1] == str(repo) and Path(args[0]).name == "repo":
        if sys.argv[3] == "blocked":
            repo.mkdir()
            (repo / "occupied").touch()
            raise OSError("publication blocked")
        raise KeyboardInterrupt

sys.addaudithook(interrupt)
try:
    errors = archive.build(["example"], repo, "help")
    assert sys.argv[3] == "blocked" and errors, errors
except KeyboardInterrupt:
    assert sys.argv[3] == "interrupt"
finally:
    archive.close()
"""
        for mode in ("interrupt", "blocked"):
            with self.subTest(mode=mode):
                parent = self.root / mode
                repo = parent / "bundle"
                repo.mkdir(parents=True)
                (repo / "Packages").write_bytes(b"good")
                result = subprocess.run([sys.executable, "-c", script, self.source, repo, mode],
                                        capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                copies = list(parent.rglob("Packages"))
                self.assertEqual(len(copies), 1)
                self.assertEqual(copies[0].read_bytes(), b"good")
                if mode == "interrupt":
                    self.assertEqual(result.stdout, "")
                    self.assertEqual(copies[0], repo / "Packages")
                else:
                    self.assertIn("rollback failed", result.stdout)
                    self.assertIn(str(copies[0].parent.parent), result.stdout)
                    self.assertTrue((repo / "occupied").exists())

    def test_successful_refresh_removes_backup(self):
        self.repo.mkdir()
        (self.repo / "Packages").write_bytes(b"previous")
        self.assertEqual([], self.archive.build(["example"], self.repo, "help"))
        self.assertIn(b"Package: example", (self.repo / "Packages").read_bytes())
        self.assertEqual(list(self.root.glob(".bundle-backup-*")), [])

    def test_download_progress(self):
        names = [f"extra-{i}" for i in range(26)]
        for name in names:
            self.package(name, "Priority: optional")
        output = io.StringIO()
        with redirect_stdout(output):
            self.assertEqual([], self.archive.build(names, self.repo, "help"))
        self.assertEqual(output.getvalue().split(), ["25/26", "26/26"])

    def test_curl_retry_limits(self):
        cmd = self.archive.download_command("https://archive.ubuntu.com/example.deb", self.root / "part")
        for option, bound in (("--retry", 5), ("--connect-timeout", 60), ("--max-time", 1800)):
            value = int(cmd[cmd.index(option) + 1])
            self.assertGreater(value, 0)
            self.assertLessEqual(value, bound)

    def test_failure_preserves_previous_archive(self):
        self.assertEqual([], self.archive.build(["gcc-14-base"], self.repo, "help"))
        before = (self.repo / "Packages").read_bytes()
        deb = self.source / "example_2_amd64.deb"
        deb.write_bytes(b"x" * deb.stat().st_size)
        for name in ("broken", "missing", "example", "--help"):
            with self.subTest(name=name):
                self.assertTrue(self.archive.build([name], self.repo, "help"))
                self.assertEqual((self.repo / "Packages").read_bytes(), before)
