"""Tests for recovery instructions and checklist content."""

from __future__ import annotations

import unittest

import _path  # noqa: F401
from nautical_recovery.checklist import format_checklist_text, get_recovery_sections


class ChecklistTests(unittest.TestCase):
    def test_checklist_covers_required_recovery_topics(self) -> None:
        sections = get_recovery_sections(status=None)
        keys = [s.key for s in sections]
        self.assertIn("root-vs-boot", keys)
        self.assertIn("snapper-verify", keys)
        self.assertIn("lts-kernel", keys)

        full_text = format_checklist_text(status=None)
        self.assertIn("EFI System Partition", full_text)
        self.assertIn("linux-lts", full_text)
        self.assertIn("Advanced options for Arch Linux", full_text)
        self.assertIn("snapper list-configs", full_text)
        self.assertNotIn("@docker", full_text)
        self.assertIn("Nautical Linux LTS - Text recovery", full_text)
        self.assertIn("Changes to /home persist", full_text)
        self.assertIn("--ignore-existing", full_text)


if __name__ == "__main__":
    unittest.main()
