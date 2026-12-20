"""Self-contained fixtures for the session runner. Never invoke Nautical."""

import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

import smoke


class RunnerTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_profile_does_not_inherit_user_paths_or_proxies(self):
        with mock.patch.dict("os.environ", {"HOME": "dummy-home", "NAUTICAL_MODEL": "dummy",
                                            "HTTPS_PROXY": "dummy", "NAUTICAL_STATE_PATH": "dummy"}):
            env = smoke.clean_env(self.root)
        for name, value in env.items():
            if name.startswith("XDG_") or name in ("HOME", "TMPDIR"):
                self.assertEqual(Path(value).parent, self.root)
                self.assertTrue(Path(value).is_dir())
        self.assertFalse({"NAUTICAL_STATE_PATH", "HTTPS_PROXY", "NAUTICAL_MODEL"} & env.keys())
        self.assertEqual(env["NAUTICAL_ENDPOINT"], "http://127.0.0.1:0/v1")

    def test_non_linux_stops_before_dispatch(self):
        with mock.patch.object(smoke.sys, "platform", "fixture"), mock.patch.object(smoke, "CLI") as cli:
            with self.assertRaises(smoke.Failed):
                smoke.run(self.root / "absent")
            cli.assert_not_called()

    @unittest.skipUnless(sys.platform == "linux", "Linux-only subprocess isolation")
    def test_child_inherits_network_filter_without_any_connection(self):
        # Set the irreversible filter in a fresh process, never in unittest.
        child = """import socket, errno
for family in (socket.AF_INET, socket.AF_INET6):
    try:
        socket.socket(family).close()
    except OSError as error:
        if error.errno != errno.EPERM: raise
    else:
        raise SystemExit(1)
for end in socket.socketpair(socket.AF_UNIX):
    end.close()
"""
        command = ("import runpy,subprocess,sys\n"
                   "runpy.run_path('smoke.py')['deny_network']()\n"
                   f"subprocess.run([sys.executable, '-I', '-B', '-c', {child!r}], check=True)")
        test = subprocess.run([sys.executable, "-I", "-B", "-c", command],
                              cwd=Path(smoke.__file__).parent, capture_output=True, timeout=8)
        self.assertEqual(test.returncode, 0)

    def test_rejections_and_dangerous_envelopes(self):
        def output(data):
            return json.dumps({"ok": True, "data": data, "message": "fixture"})
        for bad in ({"preview": {}}, {"applied": True}, {"mode": "model"}, {"mode": "chat"},
                    {"explanation": "fixture"}, None):
            with self.assertRaises(smoke.Failed):
                smoke.decode(0, output(bad))
        rejected = json.dumps({"ok": False, "data": None, "message": "fixture"})
        smoke.decode(1, rejected, rejected=True)
        for code in (0, -9):
            with self.assertRaises(smoke.Failed):
                smoke.decode(code, rejected, rejected=True)

    def test_report_excludes_errors_and_does_not_overwrite(self):
        results = smoke.Results()
        with results.case("first"):
            raise ValueError("synthetic-private-detail")
        with results.case("second"):
            smoke.require(True)
        encoded = json.dumps(results.report())
        self.assertNotIn("synthetic-private-detail", encoded)
        self.assertEqual(results.report()["failed_ids"], ["first"])
        report = self.root / "results.json"
        smoke.save_report(report, encoded)
        with self.assertRaises(FileExistsError):
            smoke.save_report(report, "replacement")
        self.assertEqual(json.loads(report.read_text()), results.report())
        if sys.platform == "linux":
            self.assertEqual(report.stat().st_mode & 0o077, 0)

    def test_topic_checks_reject_wrong_route_or_missing_substance(self):
        expected = {q: (key, phrase) for key, q, phrase in smoke.GUIDES}

        def fake(*args, text=""):
            if args[0] == "guide":
                rows = [dict(id=k, title="Example", source="Fixture", body=p, keywords=[k])
                        for k, _, p in smoke.GUIDES if len(args) == 1 or k == args[1]]
                return {"data": {"topics": rows, "schema": 1}}
            key, phrase = expected[json.loads(text)["query"]]
            if key == "pacman-owner":
                phrase = "unrelated"
            if key == "pacman-files":
                key = "pacman-installed"
            return {"message": phrase, "data": dict(mode="observation", decision="answer",
                    reason="quick_reference", guide_id=key, evidence=[], sources=[])}

        results = smoke.Results()
        smoke.check_guides(fake, results)
        self.assertEqual(set(results.failed), {"route-pacman-owner", "route-pacman-files"})

    def test_security_allows_unavailable_but_rejects_extra_raw_fields(self):
        labels = ["Integrity · " + p for p in ("pacman", "systemd", "archlinux-keyring", "sudo")]
        labels += ["ufw.service", "firewalld.service", "nftables.service", "Package database",
                   "Desktop state privacy", "Assistant data privacy", "Assistant settings privacy"]
        checks = [dict(check=name, status="unavailable", reason="fixture") for name in labels]
        data = dict(mode="security", checks=checks, attention=0, unavailable=len(checks))
        smoke.check_security(data)
        checks[0]["raw_output"] = "synthetic-private-detail"
        with self.assertRaises(smoke.Failed):
            smoke.check_security(data)

    def test_security_package_findings_require_fixed_text_and_consistent_counts(self):
        evidence = dict(package_name="sudo", status="review_needed", truncated=False, total_files=243,
                        altered_files=1, finding="A checksum could not be calculated. File permissions may limit access.")
        def check(ev):
            smoke.check_package("Integrity · sudo", "attention", ev)

        check(evidence)
        check(dict(package_name="sudo", status="review_needed", truncated=False))
        partial = dict(package_name="sudo", status="incomplete", truncated=True,
                       finding="Output was truncated. The check is incomplete.")
        check(partial)
        for invalid in [dict(evidence, finding="private-canary"), dict(evidence, raw="private-canary"),
                        dict(evidence, total_files=True), dict(evidence, altered_files=244),
                        dict(evidence, finding="No differences reported."), dict(partial, altered_files=0)]:
            with self.assertRaises(smoke.Failed):
                check(invalid)

    def test_unavailable_session_still_has_unique_fixed_ids(self):
        def unavailable(*args, **kwargs):
            raise smoke.Failed()

        results = smoke.Results()
        smoke.check_guides(unavailable, results)
        smoke.check_system(unavailable, results)
        smoke.check_memory(unavailable, self.root, results)
        smoke.check_manual(unavailable, self.root, results)
        self.assertEqual(len(results.failed), len(set(results.failed)))
        self.assertEqual(len(results.failed), 44)  # The audit check runs in the CLI entry point.
        self.assertFalse(results.passed)


if __name__ == "__main__":
    unittest.main()
