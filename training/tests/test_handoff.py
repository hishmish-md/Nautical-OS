"""Pure Python tests. Construct tiny synthetic bundles and never launch their contents."""

import importlib.util
import io
import json
import os
import stat
import sys
import tempfile
import unittest
import warnings
import zipfile
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import handoff
import launch
import verify_export


def write_json(path, value):
    path.write_bytes(json.dumps(value, separators=(",", ":")).encode())


def fixture_sources():
    return {
        "dataset/training/run.py": b"raise SystemExit('fixture must never execute')\n",
        "dataset/training/evaluate.py": b"# fixture\r\n",
        "dataset/training/core.py": b"# preserve CRLF\r\n",
        "dataset/training/Light.json": b'{"id":"tiny","revision":"one"}\r\n',
        "dataset/training/Full.json": b'{"id":"large","revision":"two"}\r\n',
        "dataset/raw/revised.jsonl": b"fixture-only bytes, no training records\n",
    }


def bundle(tmp, extra=None):
    blobs = fixture_sources()
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as z:
        for name, body in blobs.items():
            z.writestr(name, body)
        if extra is not None:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                z.writestr(extra, b"extra")
                name = extra.filename if isinstance(extra, zipfile.ZipInfo) else extra
                blobs[name] = b"extra"

    def entry(data):
        return {"bytes": len(data), "sha256": handoff.sha(data)}

    raw = stream.getvalue()
    archive = tmp / "fixture.zip"
    archive.write_bytes(raw)
    lock = {
        "archive": entry(raw),
        "notebook": entry(b"fixture-notebook"),
        "profiles": {tier: json.loads(blobs[f"dataset/training/{tier}.json"]) for tier in handoff.TIERS},
        "signature": {
            "data": handoff.sha(blobs["dataset/raw/revised.jsonl"]),
            "code": handoff.sha(blobs["dataset/training/run.py"] + blobs["dataset/training/core.py"]),
        },
        "members": {name: entry(body) for name, body in blobs.items()},
    }
    return archive, lock


def shard(name):
    body = json.dumps({name: {"dtype": "F32", "shape": [1], "data_offsets": [0, 4]}}).encode()
    body += b" " * (-len(body) % 8)
    return len(body).to_bytes(8, "little") + body + bytes(4)


def manifest(directory):
    lines = [f"{handoff.sha(p.read_bytes())}  {p.name}\n" for p in sorted(directory.iterdir()) if p.name != "SHA256SUMS"]
    (directory / "SHA256SUMS").write_bytes("".join(lines).encode())


def export(directory, lock, kind):
    directory.mkdir()
    profile = handoff.signature(lock, "Light")
    write_json(directory / "nautical-model.json", {
        **profile, "provider": "vllm", "precision": verify_export.FORMATS[kind],
    })
    config = {"model_type": "fixture"}
    if kind == "bnb4":
        config["quantization_config"] = {"quant_method": "bitsandbytes", "bnb_4bit_quant_type": "nf4"}
    write_json(directory / "config.json", config)
    write_json(directory / "tokenizer.json", {"model": "fixture"})
    (directory / "model.safetensors").write_bytes(shard("one"))
    manifest(directory)


class PrivateHandoff(unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory(prefix="nautical-handoff-")
        self.addCleanup(scratch.cleanup)
        self.tmp = Path(scratch.name)
        self.work = self.tmp / "new"
        self.archive, self.lock = bundle(self.tmp)

    def test_public_lock_and_nonrecord_references(self):
        source = handoff.source_lock()
        self.assertEqual(len(source["members"]), 18)
        self.assertEqual(len(launch.pins()), 8)
        refs = handoff.HERE / "reference"
        for file in refs.rglob("*.json"):
            name = "dataset/" + file.relative_to(refs).as_posix()
            body = file.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
            self.assertEqual(handoff.sha(body), source["members"][name]["sha256"])
        self.assertEqual(len(json.loads((refs / "registry/operations.json").read_bytes())["operations"]), 19)

    def test_exact_hydration_and_no_overwrite(self):
        notebook = self.tmp / "source.ipynb"
        notebook.write_bytes(b"fixture-notebook")
        handoff.hydrate(self.archive, self.work, self.lock, notebook)
        for name, body in fixture_sources().items():
            self.assertEqual((self.work / name).read_bytes(), body)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.work.stat().st_mode), 0o700)
        with self.assertRaises(ValueError):
            handoff.hydrate(self.archive, self.work, self.lock)
        with self.assertRaises(ValueError):
            handoff.private_location(handoff.HERE / "private")

    def test_corrupt_archive_and_notebook_are_rejected_before_write(self):
        notebook = self.tmp / "source.ipynb"
        notebook.write_bytes(b"different")
        with self.assertRaises(ValueError):
            handoff.hydrate(self.archive, self.work, self.lock, notebook)
        data = bytearray(self.archive.read_bytes())
        data[-1] ^= 1
        self.archive.write_bytes(data)
        with self.assertRaises(ValueError):
            handoff.hydrate(self.archive, self.work, self.lock)
        self.assertFalse(self.work.exists())

    def test_member_and_code_hashes_are_independent(self):
        self.lock["signature"]["code"] = "1" * 64
        with self.assertRaises(ValueError):
            handoff.hydrate(self.archive, self.work, self.lock)
        self.archive, self.lock = bundle(self.tmp)
        self.lock["members"]["dataset/training/evaluate.py"]["sha256"] = "0" * 64
        with self.assertRaises(ValueError):
            handoff.hydrate(self.archive, self.work, self.lock)
        self.assertFalse(self.work.exists())

    def test_unexpected_links_traversal_and_duplicates_fail(self):
        link = zipfile.ZipInfo("dataset/fake-link")
        link.create_system = 3
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for name in ("dataset/../outside", "dataset/training/core.py", "dataset/other\\evil", "/dataset/file", link):
            archive, lock = bundle(self.tmp, name)
            with self.subTest(member=str(name)), self.assertRaises(ValueError):
                handoff.hydrate(archive, self.work, lock)
        self.assertFalse(self.work.exists())

    def test_injected_source_or_reformatted_crlf_is_rejected(self):
        handoff.hydrate(self.archive, self.work, self.lock)
        extra = self.work / "dataset/training/shadow.py"
        extra.write_bytes(b"unexpected")
        with self.assertRaises(ValueError):
            handoff.verify_workspace(self.work, self.lock)
        extra.unlink()
        path = self.work / "dataset/training/core.py"
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n"))
        with self.assertRaises(ValueError):
            handoff.verify_workspace(self.work, self.lock)

    def test_stage_arguments_and_approval(self):
        handoff.hydrate(self.archive, self.work, self.lock)

        def args(stage, *options, run="pilot"):
            return launch.arguments().parse_args([str(self.work), stage, "--tier", "Light", "--run", run, *options])

        _, job, argv = launch.prepare(args("check"), self.lock)
        self.assertNotIn("--approved", argv)
        with self.assertRaises(ValueError):
            launch.prepare(args("train", "--approved", "--pin-merge-cpu"), self.lock)
        _, _, cpu = launch.prepare(args("merge", "--approved", "--pin-merge-cpu"), self.lock)
        self.assertEqual(cpu[2], str(launch.HERE / "merge_cpu.py"))
        self.assertEqual(cpu[3], "merge")
        self.assertIn("--approved", cpu)
        self.assertFalse(job.exists())
        for stage in launch.STAGES[1:]:
            with self.subTest(stage=stage), self.assertRaises(ValueError):
                launch.prepare(args(stage), self.lock)
        with self.assertRaises(ValueError):
            launch.prepare(args("check", run="../another"), self.lock)
        with self.assertRaises(ValueError):
            launch.prepare(args("train", "--approved", "--baseline"), self.lock)
        _, _, argv = launch.prepare(args("validation", "--baseline", "--reshuffle", "--approved"), self.lock)
        self.assertEqual(argv[-3:], ["--baseline", "--reshuffle", "--approved"])
        self.assertEqual(launch.child_environment(False)["HF_HUB_OFFLINE"], "1")
        with patch.object(launch, "source_lock", return_value=self.lock), \
             patch.object(launch.subprocess, "run") as external, patch("sys.stdout", new=io.StringIO()):
            self.assertEqual(launch.run(args("train", "--plan")), 0)
            external.assert_not_called()
        self.assertFalse(job.exists())

    def test_smoke_signature_gates_resume(self):
        handoff.hydrate(self.archive, self.work, self.lock)
        args = launch.arguments().parse_args([str(self.work), "train", "--tier", "Light", "--run", "x", "--approved"])
        _, job, _ = launch.prepare(args, self.lock)
        job.mkdir(parents=True)
        write_json(job / "checks.json", {"signature": handoff.signature(self.lock, "Light")})
        write_json(job / "smoke-passed.json", handoff.signature(self.lock, "Full"))
        with self.assertRaises(ValueError):
            launch.prerequisites(args, self.lock, job)
        write_json(job / "smoke-passed.json", handoff.signature(self.lock, "Light"))
        launch.prerequisites(args, self.lock, job)

    def test_exports_check_both_formats_and_refuse_corruption(self):
        for kind in ("merged", "bnb4"):
            path = self.tmp / kind
            export(path, self.lock, kind)
            result = verify_export.verify(path, "Light", kind, self.lock)
            self.assertTrue(result["verified"])
            self.assertFalse(result["inference_tested"])
            with self.assertRaises(ValueError):
                verify_export.verify(path, "Full", kind, self.lock)
            (path / "model.safetensors").write_bytes(b"incomplete")
            with self.assertRaises(ValueError):
                verify_export.verify(path, "Light", kind, self.lock)
            manifest(path)
            with self.assertRaises(ValueError):
                verify_export.verify(path, "Light", kind, self.lock)

    def test_extra_files_and_bad_index_are_rejected(self):
        path = self.tmp / "merged"
        export(path, self.lock, "merged")
        (path / "another.safetensors").write_bytes(shard("two"))
        with self.assertRaises(ValueError):
            verify_export.verify(path, "Light", "merged", self.lock)
        write_json(path / "model.safetensors.index.json", {"weight_map": {"one": "another.safetensors"}})
        manifest(path)
        with self.assertRaises(ValueError):
            verify_export.verify(path, "Light", "merged", self.lock)
        write_json(path / "model.safetensors.index.json",
                   {"weight_map": {"one": "model.safetensors", "two": "another.safetensors"}})
        manifest(path)
        self.assertEqual(verify_export.verify(path, "Light", "merged", self.lock)["shards"], 2)

    def test_repository_importer_accepts_verified_exports(self):
        script = handoff.REPO / "tools" / "import_export.py"
        spec = importlib.util.spec_from_file_location("fixture_import_export", script)
        importer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(importer)
        for kind in ("merged", "bnb4"):
            source, target = self.tmp / kind, self.tmp / "handoff" / kind
            export(source, self.lock, kind)
            before = verify_export.verify(source, "Light", kind, self.lock)
            with patch("sys.stdout", new=io.StringIO()):
                importer.pull(source, target)
            self.assertEqual(verify_export.verify(target, "Light", kind, self.lock), before)


if __name__ == "__main__":
    unittest.main()
