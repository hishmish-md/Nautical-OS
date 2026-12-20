"""Release inventory checks use artificial package databases and Cargo metadata."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

import inventory


class InventoryTest(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def package(self, image, name, license_id, version="1"):
        directory = self.root / image / "var/lib/pacman/local" / (name + "-" + version)
        directory.mkdir(parents=True)
        desc = f"%NAME%\n{name}\n\n%VERSION%\n{version}\n"
        if license_id:
            desc += f"\n%LICENSE%\n{license_id}\n"
        (directory / "desc").write_text(desc)
        (directory / "files").write_text("%FILES%\nusr/share/licenses/\nusr/share/licenses/test/LICENSE\n")

    def test_restricted_packages_and_notice_paths_in_both_images(self):
        self.package("live", "podman", "Apache-2.0")
        self.package("target", "dunst", "BSD-3-Clause")
        self.package("target", "docker", "Apache-2.0")
        self.package("target", "local", "LicenseRef-Private")
        self.package("target", "unclassified", "")
        result = inventory.report(self.root / "live", self.root / "target", [])
        self.assertEqual(result["review"]["live"]["unexpected_packages"], ["podman"])
        target = result["review"]["target"]
        self.assertEqual(target["unexpected_packages"], ["docker", "dunst"])
        self.assertEqual(target["custom_license"], ["local"])
        self.assertEqual(target["missing_license"], ["unclassified"])
        self.assertEqual(result["packages"]["target"]["local"]["notices"],
                         ["usr/share/licenses/test/LICENSE"])

    def test_fails_on_empty_image_or_ambiguous_database(self):
        with self.assertRaises(ValueError):
            inventory.packages(self.root / "target")
        for version in ("1", "2"):
            self.package("target", "duplicate", "MIT", version)
        with self.assertRaises(ValueError):
            inventory.packages(self.root / "target")

    def test_counts_runtime_and_build_edges_but_excludes_dev_only_edges(self):
        graph = self.root / "metadata.json"
        ids = ("root", "build", "dev", "shared")
        def edge(name, kind):
            return {"pkg": name, "dep_kinds": [{"kind": kind}]}
        graph.write_text(json.dumps({
            "packages": [{"id": name, "name": name, "version": "1.2.3", "license": "MIT",
                          "source": None if name == "root" else "registry+test"} for name in ids],
            "resolve": {"root": "root", "nodes": [
                {"id": "root", "deps": [edge("build", "build"), edge("dev", "dev")]},
                {"id": "dev", "deps": [edge("shared", "dev")]},
                {"id": "build", "deps": [edge("shared", None)]},
                {"id": "shared", "deps": []},
            ]},
        }))
        self.assertEqual(sorted(inventory.dependencies([graph, graph])),
                         ["build@1.2.3", "shared@1.2.3"])


if __name__ == "__main__":
    unittest.main()
