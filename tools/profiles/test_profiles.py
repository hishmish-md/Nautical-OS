"""Unit tests for the Nautical build profile configurator."""

from __future__ import annotations

import itertools
import json
import re
import shutil
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

TOOL_DIR = Path(__file__).resolve().parent
REPO_ROOT = TOOL_DIR.parents[1]
if str(TOOL_DIR) not in sys.path:
    sys.path.insert(0, str(TOOL_DIR))

import catalog_bridge  # noqa: E402
import render  # noqa: E402
import template  # noqa: E402


class CatalogParityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.catalog_mod = catalog_bridge.load_catalog_module()
        cls.model = catalog_bridge.build_model(cls.catalog_mod)

    def test_trusted_catalog_path_not_from_config(self) -> None:
        loaded_file = Path(self.catalog_mod.__file__).resolve()
        self.assertEqual(loaded_file, (REPO_ROOT / "packaging" / "catalog.py").resolve())
        self.assertNotIn("config", loaded_file.parts)

    def test_checked_in_desktop_profiles_match_catalog(self) -> None:
        for profile_id in ("standard", "no-assistant", "desktop-core"):
            self.assertIn(profile_id, self.model["profiles"])
            expected = self.catalog_mod.manifest(profile_id)
            actual = self.model["profiles"][profile_id]["manifest"]
            self.assertEqual(actual, expected)

        self.assertTrue(self.model["profiles"]["standard"]["complete_supported"])
        self.assertFalse(self.model["profiles"]["no-assistant"]["complete_supported"])
        self.assertFalse(self.model["profiles"]["desktop-core"]["complete_supported"])

    def test_dependency_propagation_and_pinned_core(self) -> None:
        # Omitting assistant drops app and voice.
        res = catalog_bridge.resolve_profile_state(self.model, "standard", ("assistant",))
        self.assertNotIn("assistant", res["modules"])
        self.assertNotIn("app", res["modules"])
        self.assertNotIn("voice", res["modules"])
        self.assertIn("runtime", res["modules"])

        # Omitting runtime drops app and voice, and disables Complete images.
        res_rt = catalog_bridge.resolve_profile_state(self.model, "standard", ("runtime",))
        self.assertNotIn("runtime", res_rt["modules"])
        self.assertNotIn("app", res_rt["modules"])
        self.assertNotIn("voice", res_rt["modules"])
        self.assertFalse(res_rt["complete_supported"])

        # Omitting app drops voice.
        res_app = catalog_bridge.resolve_profile_state(self.model, "standard", ("app",))
        self.assertNotIn("app", res_app["modules"])
        self.assertNotIn("voice", res_app["modules"])
        self.assertIn("assistant", res_app["modules"])
        self.assertIn("runtime", res_app["modules"])

        # Pinned core components cannot be omitted.
        for pinned in ("desktop", "keyring", "identity", "art"):
            with self.assertRaises(ValueError):
                catalog_bridge.resolve_profile_state(self.model, "standard", (pinned,))

    def test_exhaustive_omission_parity_with_catalog(self) -> None:
        optional = [
            k for k in self.model["module_order"] if not self.model["components"][k]["pinned"]
        ]
        for profile_id in self.model["profile_order"]:
            for r in range(len(optional) + 1):
                for subset in itertools.combinations(optional, r):
                    expected = self.catalog_mod.manifest(profile_id, omit=subset)
                    actual = catalog_bridge.resolve_profile_state(
                        self.model, profile_id, subset
                    )
                    for field in ("modules", "packages", "compile", "programs", "requested"):
                        self.assertEqual(
                            actual[field],
                            expected[field],
                            f"Mismatch for {profile_id} omit={subset} field={field}",
                        )

    def test_group_preservation_under_omit(self) -> None:
        # Omitting voice on standard keeps voice group packages.
        res_voice = catalog_bridge.resolve_profile_state(self.model, "standard", ("voice",))
        self.assertIn("voice", res_voice["groups"])
        self.assertIn("whisper-cpp", res_voice["requested"])
        self.assertIn("espeak-ng", res_voice["requested"])

        # Omitting runtime on standard keeps models group package llama-cpp.
        res_rt = catalog_bridge.resolve_profile_state(self.model, "standard", ("runtime",))
        self.assertIn("models", res_rt["groups"])
        self.assertIn("llama-cpp", res_rt["requested"])

        # Omitting workbench removes workbench-only Arch deps but keeps development group.
        res_wb = catalog_bridge.resolve_profile_state(self.model, "standard", ("workbench",))
        self.assertIn("rust", res_wb["requested"])
        self.assertNotIn("docker", res_wb["requested"])
        self.assertNotIn("rootlesskit", res_wb["requested"])
        self.assertNotIn("slirp4netns", res_wb["requested"])
        self.assertNotIn("fuse-overlayfs", res_wb["requested"])


class MalformedInputTests(unittest.TestCase):
    def setUp(self) -> None:
        self.sandbox = TOOL_DIR / "_tmp_test_sandbox"
        if self.sandbox.exists():
            shutil.rmtree(self.sandbox)
        self._copy_minimal_repo(self.sandbox)
        self.catalog_mod = catalog_bridge.load_catalog_module()

    def tearDown(self) -> None:
        if self.sandbox.exists():
            shutil.rmtree(self.sandbox)

    def _copy_minimal_repo(self, dest: Path) -> None:
        (dest / "config" / "packages").mkdir(parents=True, exist_ok=True)
        (dest / "desktop").mkdir(parents=True, exist_ok=True)
        (dest / "packaging").mkdir(parents=True, exist_ok=True)

        shutil.copy2(REPO_ROOT / "config" / "project.toml", dest / "config" / "project.toml")
        shutil.copy2(REPO_ROOT / "config" / "profiles.toml", dest / "config" / "profiles.toml")
        shutil.copy2(
            REPO_ROOT / "packaging" / "components.toml",
            dest / "packaging" / "components.toml",
        )
        shutil.copy2(REPO_ROOT / "desktop" / "packages.txt", dest / "desktop" / "packages.txt")
        for txt in (REPO_ROOT / "config" / "packages").glob("*.txt"):
            shutil.copy2(txt, dest / "config" / "packages" / txt.name)

    def test_unknown_component_in_profile_omit(self) -> None:
        (self.sandbox / "config" / "profiles.toml").write_text(
            '[standard]\nomit = ["nonexistent"]\ngroups = []\n',
            encoding="utf-8",
        )
        with mock.patch.object(self.catalog_mod, "ROOT", self.sandbox):
            with self.assertRaises(ValueError):
                catalog_bridge.build_model(self.catalog_mod)

    def test_invalid_profile_schema_keys(self) -> None:
        (self.sandbox / "config" / "profiles.toml").write_text(
            '[standard]\nomit = []\ngroups = []\nextra = true\n',
            encoding="utf-8",
        )
        with mock.patch.object(self.catalog_mod, "ROOT", self.sandbox):
            with self.assertRaises(ValueError):
                catalog_bridge.build_model(self.catalog_mod)

    def test_forbidden_package_group_rejected(self) -> None:
        (self.sandbox / "config" / "profiles.toml").write_text(
            '[standard]\nomit = []\ngroups = ["build-deps"]\n',
            encoding="utf-8",
        )
        with mock.patch.object(self.catalog_mod, "ROOT", self.sandbox):
            with self.assertRaises(ValueError):
                catalog_bridge.build_model(self.catalog_mod)

    def test_duplicate_package_group_rejected(self) -> None:
        (self.sandbox / "config" / "profiles.toml").write_text(
            '[standard]\nomit = []\ngroups = ["development", "development"]\n',
            encoding="utf-8",
        )
        with mock.patch.object(self.catalog_mod, "ROOT", self.sandbox):
            with self.assertRaises(ValueError):
                catalog_bridge.build_model(self.catalog_mod)

    def test_invalid_package_name_in_txt_rejected(self) -> None:
        (self.sandbox / "config" / "packages" / "development.txt").write_text(
            "git\n../bad-pkg\n",
            encoding="utf-8",
        )
        with mock.patch.object(self.catalog_mod, "ROOT", self.sandbox):
            with self.assertRaises(ValueError):
                catalog_bridge.build_model(self.catalog_mod)

    def test_invalid_project_version_rejected(self) -> None:
        content = (self.sandbox / "config" / "project.toml").read_text(encoding="utf-8")
        (self.sandbox / "config" / "project.toml").write_text(
            content.replace('version = "0.1.0"', 'version = "0.1"'),
            encoding="utf-8",
        )
        with mock.patch.object(self.catalog_mod, "ROOT", self.sandbox):
            with self.assertRaises(ValueError):
                catalog_bridge.build_model(self.catalog_mod)

    def test_invalid_output_paths_rejected(self) -> None:
        with self.assertRaises(ValueError):
            render.validate_output_path("")
        with self.assertRaises(ValueError):
            render.validate_output_path("bad\x00name.html")
        with self.assertRaises(ValueError):
            render.validate_output_path(str(TOOL_DIR))
        with self.assertRaises(FileNotFoundError):
            render.validate_output_path(str(TOOL_DIR / "no_such_dir" / "out.html"))


class RenderSecurityAndCliTests(unittest.TestCase):
    def test_html_security_and_offline_invariants(self) -> None:
        model = catalog_bridge.build_model()
        doc = template.render_html(model)

        self.assertIn("default-src 'none'", doc)
        self.assertIn("connect-src 'none'", doc)
        self.assertIn("form-action 'none'", doc)
        self.assertIn("base-uri 'none'", doc)

        forbidden_tokens = (
            "http://",
            "https://",
            "localStorage",
            "sessionStorage",
            "indexedDB",
            "document.cookie",
            "navigator.clipboard",
            "innerHTML",
            "outerHTML",
            "fetch(",
            "XMLHttpRequest",
        )
        for token in forbidden_tokens:
            self.assertNotIn(token, doc, f"Forbidden token found in HTML: {token}")

        # Verify embedded JSON parses cleanly and contains all profiles.
        match = re.search(
            r'<script id="nautical-profile-data" type="application/json">(.*?)</script>',
            doc,
            re.DOTALL,
        )
        self.assertIsNotNone(match)
        parsed = json.loads(match.group(1))
        self.assertEqual(parsed["profile_order"], ["standard", "no-assistant", "desktop-core"])

    def test_script_and_html_injection_escaping(self) -> None:
        model = catalog_bridge.build_model()
        payload = '</script><img src=x onerror="alert(1)">'
        model["profiles"]["standard"]["summary"] = payload
        doc = template.render_html(model)

        self.assertNotIn(payload, doc)
        self.assertIn("&lt;/script&gt;&lt;img", doc)
        self.assertIn("\\u003c/script\\u003e\\u003cimg", doc)

    def test_cli_isolated_render_and_cleanup(self) -> None:
        out_file = TOOL_DIR / "_tmp_profiles_cli.html"
        if out_file.exists():
            out_file.unlink()
        try:
            proc = subprocess.run(
                [
                    sys.executable,
                    "-IB",
                    str(TOOL_DIR / "render.py"),
                    "--output",
                    str(out_file),
                ],
                cwd=str(REPO_ROOT),
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(proc.returncode, 0, proc.stderr)
            self.assertTrue(out_file.is_file())
            content = out_file.read_text(encoding="utf-8")
            self.assertIn("Nautical Build Profile Configurator", content)
        finally:
            if out_file.exists():
                out_file.unlink()

    def test_readme_has_no_semicolons(self) -> None:
        readme = (TOOL_DIR / "README.md").read_text(encoding="utf-8")
        self.assertNotIn(";", readme)


if __name__ == "__main__":
    unittest.main()
