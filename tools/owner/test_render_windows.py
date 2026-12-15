"""Synthetic unit tests for render_windows.py. No network, real signatures or cmd execution."""
import ast
from contextlib import redirect_stderr, redirect_stdout
import hashlib
import importlib.util
import io
import os
from pathlib import Path
import re
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("render_windows", HERE / "render_windows.py")
RENDER = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(RENDER)
FP = "0123456789ABCDEF0123456789ABCDEF01234567"


class RenderWindowsTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory(dir=HERE, prefix="render test ")
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "Verify Release.cmd"

    def invoke(self, *args, expected=0):
        buf = io.StringIO()
        with redirect_stdout(buf), redirect_stderr(buf):
            code = RENDER.main(list(args))
        self.assertEqual(code, expected, buf.getvalue())
        return buf.getvalue()

    def test_renders_ascii_crlf_and_command_order(self):
        self.invoke("--fingerprint", FP, "--output", str(self.output))
        raw = self.output.read_bytes()
        text = raw.decode("ascii")
        self.assertTrue(raw.endswith(b"\r\n"))
        stripped = raw.replace(b"\r\n", b"")
        self.assertNotIn(b"\r", stripped)
        self.assertNotIn(b"\n", stripped)
        self.assertEqual(raw, RENDER.render_batch(FP))

        contents_sha = hashlib.sha256((HERE / "verify_contents.py").read_bytes()).hexdigest()
        media_sha = hashlib.sha256((HERE.parent / "verify_media.py").read_bytes()).hexdigest()
        self.assertIn(contents_sha, text)
        self.assertIn(media_sha, text)

        lines = text.split("\r\n")[:-1]
        self.assertFalse(any("if errorlevel" in line.lower() for line in lines))
        self.assertGreaterEqual(lines.count('if not "%ERRORLEVEL%"=="0" ('), 4)
        self.assertEqual(lines.count("if not defined NAUTICAL_BATCH pause"), 2)

        ordered = [
            "setlocal EnableExtensions DisableDelayedExpansion",
            'set "ERRORLEVEL="',
            "ver >nul",
            'cd /d "%~dp0"',
            r'set "PY=%ProgramFiles%\Python315\python.exe"',
            f'set "FPR={FP}"',
            'if not exist "%PY%" (',
            '"%PY%" -ISB -c "',
            '"%PY%" -ISB verify_contents.py verify --fingerprint %FPR% --quick',
            '"%PY%" -ISB verify_media.py --fingerprint %FPR% '
            "nautical-0.1.0-desktop-x86_64.iso nautical-0.1.0-complete-x86_64.iso",
            "exit /b 0",
            ":fail",
            'set "RC=%ERRORLEVEL%"',
            'if "%RC%"=="0" set "RC=1"',
            "exit /b %RC%",
        ]
        pos = -1
        for needle in ordered:
            idx = text.find(needle, pos + 1)
            self.assertGreater(idx, pos, f"Missing or out of order: {needle}")
            pos = idx

    def test_custom_python_dir_and_injection_rejection(self):
        for valid in ("Python311", "Python312", "Python315"):
            rendered = RENDER.render_batch(FP, valid).decode("ascii")
            self.assertIn(f'set "PY=%ProgramFiles%\\{valid}\\python.exe"', rendered)
        bad_dirs = [
            "",
            "Python3",
            "Python39",
            "Python310",
            "Python3150",
            "Python215",
            "python315",
            r"Python315\..\evil",
            "Python315&calc",
            "Python315%TEMP%",
            'Python315" & calc',
            "Python315\n@echo hi",
            "Python3a",
        ]
        for bad in bad_dirs:
            self.invoke("--fingerprint", FP, "--python-dir", bad, "--output", str(self.output), expected=1)
            self.assertFalse(self.output.exists())

    def test_fingerprint_validation_and_injection_rejection(self):
        bad_fps = [
            "",
            "a" * 40,
            "A" * 39,
            "A" * 41,
            "G" * 40,
            ("AAAA " * 8).strip(),
            "A" * 38 + "&1",
            "A" * 40 + "&calc",
            "A" * 40 + "\r\necho pwn",
            "A" * 39 + "\n",
            "%FPR%" + "A" * 35,
            "0123456789abcdef0123456789ABCDEF01234567",
        ]
        for bad in bad_fps:
            self.invoke("--fingerprint", bad, "--output", str(self.output), expected=1)
            self.assertFalse(self.output.exists())

    def test_output_validation_and_no_overwrite(self):
        bad_outputs = [
            self.root / "verify release.cmd",
            self.root / "Verify Release.bat",
            self.root / "Other.cmd",
            self.root / "sub" / ".." / "Verify Release.cmd",
            "//server/share/Verify Release.cmd",
            str(self.output) + "\n",
        ]
        for bad in bad_outputs:
            self.invoke("--fingerprint", FP, "--output", str(bad), expected=1)
        self.assertFalse(self.output.exists())

        original = b"existing sentinel\r\n"
        self.output.write_bytes(original)
        out = self.invoke("--fingerprint", FP, "--output", str(self.output), expected=1)
        self.assertIn("exists", out.lower())
        self.assertEqual(self.output.read_bytes(), original)

    def test_digest_changes_and_rejects_crlf_or_empty_fixture(self):
        fake_contents = self.root / "verify_contents.py"
        fake_media = self.root / "verify_media.py"
        fake_contents.write_bytes(b"print('contents v1')\n")
        fake_media.write_bytes(b"print('media v1')\n")

        first = RENDER.render_batch(FP, contents_script=fake_contents, media_script=fake_media).decode("ascii")
        c1 = hashlib.sha256(b"print('contents v1')\n").hexdigest()
        m1 = hashlib.sha256(b"print('media v1')\n").hexdigest()
        self.assertIn(c1, first)
        self.assertIn(m1, first)

        fake_contents.write_bytes(b"print('contents v2')\n")
        second = RENDER.render_batch(FP, contents_script=fake_contents, media_script=fake_media).decode("ascii")
        c2 = hashlib.sha256(b"print('contents v2')\n").hexdigest()
        self.assertNotIn(c1, second)
        self.assertIn(c2, second)
        self.assertIn(m1, second)

        fake_media.write_bytes(b"print('media v2')\n")
        third = RENDER.render_batch(FP, contents_script=fake_contents, media_script=fake_media).decode("ascii")
        m2 = hashlib.sha256(b"print('media v2')\n").hexdigest()
        self.assertNotIn(m1, third)
        self.assertIn(m2, third)

        fake_media.write_bytes(b"print('crlf')\r\n")
        with self.assertRaises(RENDER.Invalid):
            RENDER.render_batch(FP, contents_script=fake_contents, media_script=fake_media)

        fake_media.write_bytes(b"")
        with self.assertRaises(RENDER.Invalid):
            RENDER.render_batch(FP, contents_script=fake_contents, media_script=fake_media)

    def test_ignores_cwd_for_checkout_scripts(self):
        decoy = self.root / "decoy"
        (decoy / "tools" / "owner").mkdir(parents=True)
        for rel in ("verify_contents.py", "verify_media.py",
                    "tools/owner/verify_contents.py", "tools/verify_media.py"):
            (decoy / rel).write_bytes(b"decoy\n")
        expected_contents = hashlib.sha256((HERE / "verify_contents.py").read_bytes()).hexdigest()
        expected_media = hashlib.sha256((HERE.parent / "verify_media.py").read_bytes()).hexdigest()
        decoy_sha = hashlib.sha256(b"decoy\n").hexdigest()

        old_cwd = os.getcwd()
        try:
            os.chdir(decoy)
            rendered = RENDER.render_batch(FP).decode("ascii")
        finally:
            os.chdir(old_cwd)
        self.assertIn(expected_contents, rendered)
        self.assertIn(expected_media, rendered)
        self.assertNotIn(decoy_sha, rendered)

    def test_no_subprocess_and_valid_inline_guard_syntax(self):
        source = (HERE / "render_windows.py").read_text("ascii")
        self.assertNotIn("subprocess", source)
        self.assertNotIn("subprocess", vars(RENDER))

        text = RENDER.render_batch(FP).decode("ascii")
        match = re.search(r'"%PY%" -ISB -c "([^"]+)"', text)
        self.assertIsNotNone(match)
        guard = match.group(1)
        self.assertNotIn("%", guard)
        ast.parse(guard)


if __name__ == "__main__":
    unittest.main()
