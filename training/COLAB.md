# Private Colab launch

Use this route only when the owner has already authorized the hosted runtime for the material and the private files are already available there. Otherwise use the [local procedure](README.md). These cells do not upload files, publish artifacts or contact a model provider for inference. Keep Drive access private and avoid sharing notebooks containing outputs.

Use a fresh Python 3.11+ GPU runtime with compatible PyTorch 2.6 or newer. Smoke, train, evaluation and quantization need CUDA. Check requires the tokenizer. Merge uses CPU and substantial host RAM. Start with Light. The source kit suggests L4 or larger for Full. Fit and performance must be measured.

### Cell 1. Locate existing private inputs

The example assumes an existing private repository directory named `Nautical` and the original ZIP and notebook in My Drive. Change the relative names to match the authorized private layout. Do not choose an active or completed experiment label.

```python
from pathlib import Path
import subprocess, sys, tempfile
from google.colab import drive

mount = Path.cwd() / "drive"
drive.mount(str(mount))
private = mount / "MyDrive"
repo = private / "Nautical"
archive = private / "Nautical-v2.1.zip"
notebook = private / "Nautical-v2.1.ipynb"
runs = private / "Nautical-private-runs"
work = Path(tempfile.mkdtemp(prefix="nautical-review-")) / "workspace"
tier = "Light"
run_id = "review-01"
job = runs / tier / run_id

def invoke(script, *args):
    cmd = [sys.executable, "-B", str(repo / script), *map(str, args)]
    subprocess.run(cmd, cwd=repo, check=True)

invoke("training/handoff.py", "inspect", archive, "--notebook", notebook)
invoke("training/handoff.py", "hydrate", archive, work, "--notebook", notebook)
invoke("training/handoff.py", "verify", work)
```

The workspace is ephemeral. Outputs persist in the private run directory. On a fresh runtime, repeat setup into a new temporary workspace. Keep the original output root, tier and run label only to resume your own trusted experiment. Do not run another worker on the same job.

### Cell 2. Install the notebook's pinned packages

The following step downloads public Python dependencies. For an offline wheel directory use pip's `--no-index` and `--find-links` options instead. Retain the runtime's CUDA-compatible torch.

```python
subprocess.run([sys.executable, "-m", "pip", "install", "-r",
                str(repo / "training/requirements.txt")], check=True)
subprocess.run([sys.executable, "-c",
                "import torch,peft,bitsandbytes,transformers; from transformers import Trainer; "
                "print(torch.__version__,torch.version.cuda,torch.cuda.is_available())"], check=True)
```

### Cell 3. Check without starting training

```python
reviewed = False
allow_model_download = False

def stage(name, *options):
    flags = ["--tier", tier, "--run", run_id, "--runs", runs]
    if name != "check":
        if not reviewed:
            raise RuntimeError("Private use review is incomplete")
        flags.append("--approved")
    if allow_model_download:
        flags.append("--allow-model-download")
    invoke("training/launch.py", work, name, *flags, *options)

stage("check")
```

If approved downloads of the pinned base are necessary, set `allow_model_download = True` before the check or first model load. Returning it to False uses cached model files only. Inspect `job / "checks.json"`, provenance, the applicable terms and representative records in the private workspace. Avoid printing examples or turn reports into the notebook.

### Cell 4. Pilot

Only after private-use review, set `reviewed = True` in this session. It defaults to False on each new session. Review the pilot's loss, evaluation loss and measured memory before launching full training.

```python
stage("smoke")
```

### Cell 5. Train

```python
stage("train")
```

### Cells 6–8. Validate

Run these calls separately. Compare baseline, tuned and reshuffled validation. Inspect per-turn errors privately.

```python
stage("validation", "--baseline")
```

```python
stage("validation")
```

```python
stage("validation", "--reshuffle")
```

### Cell 9. Held-out test

Run once after freezing the selected adapter and evaluation criteria.

```python
stage("test")
```

### Cell 10. CPU merge

```python
stage("merge")
invoke("training/verify_export.py", job / "merged", "--tier", tier, "--format", "merged")
```

### Cell 11. Optional persistent NF4 export

```python
stage("quantize")
invoke("training/verify_export.py", job / "bnb4", "--tier", tier, "--format", "bnb4")
```

### Cell 12. Optional private handoff

Use the existing private Drive only. Choose a fresh destination. The copy needs space for another export. If the intended handoff is local, skip this cell and use the [local handoff](README.md#7-hand-off-one-verified-export-privately) when the verified source directory is available locally.

```python
kind = "bnb4"
destination = private / "Nautical-private-exports" / f"{tier}-{run_id}-{kind}"
if destination.exists():
    raise FileExistsError("Choose a fresh handoff destination")
invoke("training/verify_export.py", job / kind, "--tier", tier, "--format", kind)
invoke("tools/import_export.py", job / kind, destination)
invoke("training/verify_export.py", destination, "--tier", tier, "--format", kind)
```

The original notebook is a source reference. These stages leave its settings and outputs untouched. No cell starts a watcher, an automatic continuation or a training job in the background.
