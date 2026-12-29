import re
import unittest

from software import manage


def select(bundle, repo, names):
    sources = manage.item_by_id(bundle)["linux"]["github"]
    pattern = next(source["match"] for source in sources if source["repo"] == repo)
    return manage.select_asset([{"name": name} for name in names], re.compile(pattern))


class LinuxAmd64Assets(unittest.TestCase):
    def test_duckdb_selects_standard_tarball(self):
        target = "duckdb-cli-linux-amd64.tar.gz"
        others = ["duckdb-cli-linux-amd64-musl.tar.gz", "duckdb_cli-linux-amd64.zip"]
        self.assertEqual(select("db-small", "duckdb/duckdb", others + [target]), {"name": target})
        self.assertIsNone(select("db-small", "duckdb/duckdb", others))

    def test_orcaslicer_skips_aarch64(self):
        arm = "OrcaSlicer_Linux_AppImage_Ubuntu2404_aarch64_V2.5.5.AppImage"
        target = "OrcaSlicer_Linux_AppImage_Ubuntu2404_V2.5.5.AppImage"
        self.assertEqual(select("slicers", "SoftFever/OrcaSlicer", [arm, target]), {"name": target})
        self.assertIsNone(select("slicers", "SoftFever/OrcaSlicer", [arm]))
