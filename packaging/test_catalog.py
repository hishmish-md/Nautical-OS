"""Check the line protocol consumed by build/*.sh for each shipped profile."""

import io
import json
from pathlib import Path
import stat
import subprocess
import sys
import tarfile
import tempfile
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

    def test_waterfox_is_separate_and_firefox_remains_installed(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import waterfox
        from catalog import manifest, selected
        for profile in ("standard", "no-assistant", "desktop-core"):
            enabled = manifest(profile)
            self.assertIn("nautical-waterfox", enabled["packages"])
            self.assertIn("waterfox", enabled["programs"])
            self.assertIn("firefox", enabled["requested"])
            self.assertNotIn("waterfox", enabled["requested"])
            self.assertIn(waterfox.VERSION, selected(profile)[0]["waterfox"]["description"])
            without = manifest(profile, omit=("waterfox",))
            self.assertNotIn("nautical-waterfox", without["packages"])
            self.assertIn("firefox", without["requested"])

    def test_corrupt_waterfox_cache_fails_before_extraction(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import waterfox
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path / waterfox.NAME).write_bytes(b"invalid archive")
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                waterfox.fetch(path)
            with self.assertRaisesRegex(ValueError, "Checksum mismatch"):
                waterfox.unpack(path, path / "stage")
            self.assertFalse((path / "stage").exists())

    def test_bibata_cursor_staging_dereferences_symlinks(self):
        sys.path.insert(0, str(Path(__file__).resolve().parent))
        import stage

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            archive = tmp_path / "Bibata-Modern-Ice.tar.xz"
            with tarfile.open(archive, "w:xz") as tf:
                for d in ("Bibata-Modern-Ice", "Bibata-Modern-Ice/cursors"):
                    di = tarfile.TarInfo(d)
                    di.type = tarfile.DIRTYPE
                    di.mode = 0o755
                    tf.addfile(di)
                idx = b"[Icon Theme]\nName=Bibata-Modern-Ice\n"
                ii = tarfile.TarInfo("Bibata-Modern-Ice/index.theme")
                ii.size = len(idx)
                ii.mode = 0o644
                tf.addfile(ii, io.BytesIO(idx))
                cur = b"Xcur\x10\x00\x00\x00"
                ci = tarfile.TarInfo("Bibata-Modern-Ice/cursors/left_ptr")
                ci.size = len(cur)
                ci.mode = 0o644
                tf.addfile(ci, io.BytesIO(cur))
                si = tarfile.TarInfo("Bibata-Modern-Ice/cursors/arrow")
                si.type = tarfile.SYMTYPE
                si.linkname = "left_ptr"
                tf.addfile(si)

            icons_root = tmp_path / "icons"
            stage.stage_bibata_cursor(archive, icons_root)
            arrow = icons_root / "Bibata-Modern-Ice/cursors/arrow"
            self.assertTrue(arrow.is_file() and not arrow.is_symlink())
            self.assertEqual(arrow.read_bytes(), cur)
            if sys.platform != "win32":
                self.assertEqual(stat.S_IMODE(arrow.stat().st_mode), 0o644)
                self.assertEqual(stat.S_IMODE(arrow.parent.stat().st_mode), 0o755)


if __name__ == "__main__":
    unittest.main()
