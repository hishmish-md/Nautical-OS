"""Check the line protocol consumed by build/*.sh for each shipped profile."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


def catalog(profile, field, *extra):
    tool = Path(__file__).with_name("catalog.py")
    return subprocess.run(
        [sys.executable, "-ISB", str(tool), "--profile", profile, field, *extra],
        check=False, capture_output=True, text=True,
    )


class CatalogLines(unittest.TestCase):
    def test_lines_correspond_to_profile_items(self):
        for profile in ("standard", "desktop-core", "no-assistant"):
            with self.subTest(profile=profile):
                data = json.loads(catalog(profile, "json").stdout)
                for field in ("modules", "compile", "programs", "packages"):
                    result = catalog(profile, field)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout.splitlines(), data[field])

    def test_desktop_core_requires_no_compilation(self):
        result = catalog("desktop-core", "compile")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, "")

    def test_bad_input_is_distinct_from_an_empty_selection(self):
        self.assertNotEqual(catalog("missing-profile", "compile").returncode, 0)
        self.assertNotEqual(catalog("desktop-core", "modules", "--complete").returncode, 0)


if __name__ == "__main__":
    unittest.main()
