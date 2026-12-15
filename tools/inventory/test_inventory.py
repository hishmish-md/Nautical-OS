"""Synthetic unit tests for the Nautical 0.1.0 offline package explorer."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL_DIR = Path(__file__).resolve().parent
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import inventory  # noqa: E402
from page import CSP_POLICY, render_html  # noqa: E402


def _write_pkg(local_db: Path, dir_name: str, desc_content: str) -> None:
    pkg_dir = local_db / dir_name
    pkg_dir.mkdir(parents=True, exist_ok=True)
    (pkg_dir / "desc").write_text(desc_content, encoding="utf-8", newline="\n")


def _build_synthetic_fixture(root: Path) -> tuple[Path, Path]:
    """Create a realistic synthetic pacman local db and matching packages file."""
    local_db = root / "local-db-secret-path-token"
    local_db.mkdir()
    (local_db / "ALPM_DB_VERSION").write_text("9\n", encoding="utf-8", newline="\n")

    _write_pkg(
        local_db,
        "glibc-2.40+r16-2",
        """%NAME%
glibc

%VERSION%
2.40+r16-2

%BASE%
glibc

%DESC%
GNU C Library
with multiline runtime description

%URL%
https://example.invalid/glibc

%ARCH%
x86_64

%BUILDDATE%
1700000000

%INSTALLDATE%
1700000100

%PACKAGER%
Builder Machine <builder@example.invalid>

%SIZE%
48123456

%REASON%
1

%LICENSE%
GPL-2.0-or-later
LGPL-2.1+

%PROVIDES%
libc.so=6-64
""",
    )

    _write_pkg(
        local_db,
        "bash-5.2.037-1",
        """%NAME%
bash

%VERSION%
5.2.037-1

%DESC%
The GNU Bourne Again shell

%ARCH%
x86_64

%ISIZE%
9123456

%GROUPS%
base
shell-tools

%LICENSE%
GPL-3.0-or-later

%DEPENDS%
glibc>=2.38
glibc<3.0

%PROVIDES%
sh

%OPTDEPENDS%
bash-completion: for tab completion
""",
    )

    _write_pkg(
        local_db,
        "g++-14.2.1+r134-1",
        """%NAME%
g++

%VERSION%
1:14.2.1+r134-1

%DESC%
C++ compiler with epoch and plus signs

%ARCH%
x86_64

%SIZE%
12000000

%REASON%
0

%LICENSE%
GPL-3.0-with-GCC-exception
MIT

%DEPENDS%
glibc
sh>=5.0
missing-runtime-lib>=2:1.0
""",
    )

    _write_pkg(
        local_db,
        "nautical-ui-0.1.0-1",
        """%NAME%
nautical-ui

%VERSION%
0.1.0-1

%DESC%
Nautical desktop assistant interface
Line two with <script>alert(1)</script> & </script>

%ARCH%
x86_64

%SIZE%
5242880

%GROUPS%
nautical

%LICENSE%
Apache-2.0
MIT

%DEPENDS%
glibc
libc.so=6-64
g++>=1:14.0

%OPTDEPENDS%
nautical-voice-en: offline English voice data
""",
    )

    packages_file = root / "packages-secret-file.txt"
    packages_file.write_text(
        "\n".join(
            [
                "bash 5.2.037-1",
                "g++ 1:14.2.1+r134-1",
                "glibc 2.40+r16-2",
                "nautical-ui 0.1.0-1",
            ]
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return local_db, packages_file


class InventoryParserTests(unittest.TestCase):
    def test_parse_desc_fields_and_exclusions(self) -> None:
        raw = """%NAME%
foo+bar

%VERSION%
2:1.2.3+r4-5

%DESC%
First line
Second line

%URL%
https://do-not-collect.invalid/foo

%PACKAGER%
Secret Packager <secret@host.local>

%BUILDDATE%
1700000000

%INSTALLDATE%
1700000001

%ARCH%
x86_64

%ISIZE%
2048

%LICENSE%
MIT
Apache-2.0

%GROUPS%
grp-a
grp-b

%DEPENDS%
glibc>=2.38
sh

%PROVIDES%
virtual-foo=1.2

%OPTDEPENDS%
opt-a: extra feature
"""
        rec = inventory.parse_desc_text(raw, "foo+bar")
        self.assertEqual(rec["name"], "foo+bar")
        self.assertEqual(rec["version"], "2:1.2.3+r4-5")
        self.assertEqual(rec["description"], "First line\nSecond line")
        self.assertEqual(rec["arch"], "x86_64")
        self.assertEqual(rec["installed_size"], 2048)
        self.assertEqual(rec["reason"], "unspecified")
        self.assertIsNone(rec["reason_raw"])
        self.assertEqual(rec["licenses"], ["MIT", "Apache-2.0"])
        self.assertEqual(rec["groups"], ["grp-a", "grp-b"])
        self.assertEqual(rec["depends_raw"], ["glibc>=2.38", "sh"])
        self.assertEqual(rec["provides"], ["virtual-foo=1.2"])
        self.assertEqual(rec["optdepends"], ["opt-a: extra feature"])
        serialized = json.dumps(rec)
        self.assertNotIn("do-not-collect", serialized)
        self.assertNotIn("Secret Packager", serialized)
        self.assertNotIn("1700000000", serialized)

    def test_reason_values(self) -> None:
        rec_dep = inventory.parse_desc_text("%NAME%\na\n\n%VERSION%\n1-1\n\n%REASON%\n1\n")
        rec_exp = inventory.parse_desc_text("%NAME%\nb\n\n%VERSION%\n1-1\n\n%REASON%\n0\n")
        rec_none = inventory.parse_desc_text("%NAME%\nc\n\n%VERSION%\n1-1\n")
        self.assertEqual(rec_dep["reason"], "dependency")
        self.assertEqual(rec_exp["reason"], "explicit")
        self.assertEqual(rec_none["reason"], "unspecified")
        self.assertIsNone(rec_none["reason_raw"])

    def test_split_dep_spec_handles_operators_plus_and_epochs(self) -> None:
        self.assertEqual(inventory.split_dep_spec("glibc>=2.38"), ("glibc", ">=2.38"))
        self.assertEqual(inventory.split_dep_spec("g++>=1:14.0"), ("g++", ">=1:14.0"))
        self.assertEqual(inventory.split_dep_spec("libc.so=6-64"), ("libc.so", "=6-64"))
        self.assertEqual(inventory.split_dep_spec("sh"), ("sh", ""))


class InventoryCrossCheckAndGraphTests(unittest.TestCase):
    def test_model_resolution_reverse_links_and_counts(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            local_db, packages_file = _build_synthetic_fixture(Path(tmp))
            model = inventory.generate_inventory(str(local_db), str(packages_file))

        self.assertEqual(model["schema"], inventory.SCHEMA_VERSION)
        self.assertEqual(model["summary"]["package_count"], 4)
        self.assertEqual(model["summary"]["nautical_count"], 1)
        self.assertEqual(model["summary"]["unresolved_dependency_entries"], 1)

        by_name = {pkg["name"]: pkg for pkg in model["packages"]}

        # Nautical classification
        self.assertTrue(by_name["nautical-ui"]["nautical"])
        self.assertFalse(by_name["bash"]["nautical"])

        # Direct, virtual, and unresolved resolution
        gpp_deps = {d["raw"]: d for d in by_name["g++"]["depends"]}
        self.assertEqual(gpp_deps["glibc"]["match"], "package")
        self.assertEqual(gpp_deps["glibc"]["targets"], ["glibc"])
        self.assertEqual(gpp_deps["sh>=5.0"]["match"], "virtual")
        self.assertEqual(gpp_deps["sh>=5.0"]["targets"], ["bash"])
        self.assertEqual(gpp_deps["missing-runtime-lib>=2:1.0"]["match"], "unresolved")
        self.assertEqual(gpp_deps["missing-runtime-lib>=2:1.0"]["targets"], [])

        # Reverse links on bash (via virtual provide sh)
        self.assertEqual(
            by_name["bash"]["required_by"],
            [{"package": "g++", "via": "sh", "specs": ["sh>=5.0"]}],
        )

        # Reverse links on glibc include grouped specs from bash plus direct and virtual from nautical-ui
        glibc_rev = by_name["glibc"]["required_by"]
        self.assertIn(
            {"package": "bash", "via": None, "specs": ["glibc<3.0", "glibc>=2.38"]},
            glibc_rev,
        )
        self.assertIn(
            {"package": "nautical-ui", "via": "libc.so", "specs": ["libc.so=6-64"]},
            glibc_rev,
        )

    def test_cross_check_detects_version_mismatch(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_db, packages_file = _build_synthetic_fixture(root)
            bad = packages_file.read_text(encoding="utf-8").replace("5.2.037-1", "5.2.037-2")
            packages_file.write_text(bad, encoding="utf-8", newline="\n")
            with self.assertRaises(ValueError) as ctx:
                inventory.generate_inventory(str(local_db), str(packages_file))
            self.assertIn("Version mismatch", str(ctx.exception))

    def test_cross_check_detects_missing_package_in_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_db, packages_file = _build_synthetic_fixture(root)
            packages_file.write_text(
                packages_file.read_text(encoding="utf-8") + "extra-pkg 1.0-1\n",
                encoding="utf-8",
                newline="\n",
            )
            with self.assertRaises(ValueError) as ctx:
                inventory.generate_inventory(str(local_db), str(packages_file))
            self.assertIn("missing from local db", str(ctx.exception))

    def test_cross_check_detects_extra_package_in_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_db, packages_file = _build_synthetic_fixture(root)
            lines = [
                ln
                for ln in packages_file.read_text(encoding="utf-8").splitlines()
                if not ln.startswith("bash ")
            ]
            packages_file.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
            with self.assertRaises(ValueError) as ctx:
                inventory.generate_inventory(str(local_db), str(packages_file))
            self.assertIn("missing from packages file", str(ctx.exception))


class SecurityAndCliTests(unittest.TestCase):
    def test_preserve_existing_report_or_input(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            output = Path(tmp) / "packages.txt"
            output.write_bytes(b"already present\n")
            with self.assertRaises(ValueError):
                inventory.validate_output_path(str(output), "--json")
            self.assertEqual(output.read_bytes(), b"already present\n")

    def test_html_security_invariants_and_no_path_leakage(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            local_db, packages_file = _build_synthetic_fixture(root)
            html_out = root / "fresh-output-token.html"
            json_out = root / "fresh-output-token.json"

            proc = subprocess.run(
                [
                    sys.executable,
                    "-ISB",
                    str(TOOL_DIR / "inventory.py"),
                    "--local-db",
                    str(local_db),
                    "--packages",
                    str(packages_file),
                    "--html",
                    str(html_out),
                    "--json",
                    str(json_out),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)

            html_text = html_out.read_text(encoding="utf-8")
            json_text = json_out.read_text(encoding="utf-8")

            # Strict CSP and offline isolation
            self.assertIn(CSP_POLICY, html_text)
            for forbidden in (
                "innerHTML",
                "outerHTML",
                "insertAdjacentHTML",
                "document.write",
                "localStorage",
                "sessionStorage",
                "document.cookie",
                "fetch(",
                "XMLHttpRequest",
                "http://",
                "https://",
            ):
                self.assertNotIn(forbidden, html_text)

            # Malicious metadata escaped safely (no raw </script> breakout)
            self.assertNotIn("<script>alert(1)</script>", html_text)
            self.assertIn("\\u003cscript\\u003ealert(1)\\u003c/script\\u003e", html_text)

            # Excluded fields never leaked
            for excluded in ("example.invalid", "Builder Machine", "1700000000"):
                self.assertNotIn(excluded, html_text)
                self.assertNotIn(excluded, json_text)

            # No filesystem path leakage
            for secret_token in (
                "local-db-secret-path-token",
                "packages-secret-file.txt",
                "fresh-output-token",
            ):
                self.assertNotIn(secret_token, html_text)
                self.assertNotIn(secret_token, json_text)

            # Valid JSON export
            parsed_json = json.loads(json_text)
            self.assertEqual(parsed_json["summary"]["package_count"], 4)

    def test_json_only_cli_path_and_empty_db(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            empty_db = root / "empty_db"
            empty_db.mkdir()
            empty_pkgs = root / "empty_pkgs.txt"
            empty_pkgs.write_text("", encoding="utf-8", newline="\n")
            json_out = root / "empty.json"

            proc = subprocess.run(
                [
                    sys.executable,
                    "-ISB",
                    str(TOOL_DIR / "inventory.py"),
                    "--local-db",
                    str(empty_db),
                    "--packages",
                    str(empty_pkgs),
                    "--json",
                    str(json_out),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr)
            parsed = json.loads(json_out.read_text(encoding="utf-8"))
            self.assertEqual(parsed["summary"]["package_count"], 0)
            html_doc = render_html(parsed)
            self.assertIn("Nautical 0.1.0", html_doc)


if __name__ == "__main__":
    unittest.main()
