# Private training handoff · Nautical v2.1

**Already have a completed v2.1 adapter or merged export?** Follow [Prepare a paired distro model](EXPORT.md) to create the vLLM NF4 and llama.cpp GGUF payloads from the same FP16 source and verify the transfer. You can skip training.

**Private evaluation only.** The training records are synthetic and their generation rights remain unresolved. Nothing in this directory grants permission to train, publish, share, redistribute or add model files to an ISO. Use the source review and checksum steps first. Only perform a model stage after the owner has established authority for that particular private use. Keep all jobs, outputs, reviews and model files outside the repository.

The source of truth is the owner's unchanged `Nautical-v2.1.zip`. The optional companion `Nautical-v2.1.ipynb` can be verified without opening or executing it. The old kit README inside the archive uses v2 filenames. Follow the v2.1 hashes here.

**Check which run you have.** The [shipped models](../docs/release.md) use the original v2 Light run and a separate v2.1 Full run. They share the revised data hash and have different runner signatures. These tools require v2.1 for both tiers. Keep original v2 artifacts and verification records separate. Stop on a signature mismatch and check the source.

| Reference | SHA-256 |
| --- | --- |
| Nautical-v2.1.zip | `36ad57bd780389c28b670ddd4cf99aaaed3f0aa5b5552e354d840e87adc36fa1` |
| Nautical-v2.1.ipynb | `3847d39f3d66c5d3b136d33f0d1631297ff9b8225e1e4903866b6da94504911f` |
| Runner code signature | `3d2a204aa285d060582714f5cdc21cf0a0764258df07aef8e2b3e0ed476ee5bd` |
| Revised data signature | `464b80062256283c965eb51f518515295315684911d8e3f1a7d840ea971e1887` |

[Source lock](source.lock.json) records all 18 archive members, both tier profiles and the original trainer's signatures. [Registry](reference/registry/operations.json) and [schema references](reference/schemas/) are review copies with LF line endings. Their JSON content matches the archive. They never replace the private workspace files. The other archive members stay private. See the [dataset card](cards/DATASET.md), [Light review template](cards/LIGHT.md), [Full review template](cards/FULL.md) and [Colab procedure](COLAB.md).

## 1. Hydrate a fresh local workspace

Run these examples in Bash from the repository root. Use Python 3.11 or newer. Set `KIT` to an existing private directory containing the two original files. The example creates a randomly named **sibling** of the repository. Leave existing experiments alone.

```bash
umask 077
KIT=../private-inputs
PRIVATE=$(mktemp -d ../nautical-review.XXXXXXXX)
WORK="$PRIVATE/workspace"
RUNS="$PRIVATE/runs"
ARCHIVE="$KIT/Nautical-v2.1.zip"
NOTEBOOK="$KIT/Nautical-v2.1.ipynb"

python3 -B training/handoff.py inspect "$ARCHIVE" --notebook "$NOTEBOOK"
python3 -B training/handoff.py hydrate "$ARCHIVE" "$WORK" --notebook "$NOTEBOOK"
python3 -B training/handoff.py verify "$WORK"
```

Omit both `--notebook` options if only the archive is available. Inspection verifies archive bytes and contents before anything is extracted. Hydration rejects a preexisting destination, a location inside the repository, duplicate paths, links, path traversal and mismatched digests. It rebuilds `WORK/dataset` without rewriting line endings. Verification checks every regular source file and rejects additions. Do not install packages inside `dataset` or open it with software that rewrites text files. If hydration is interrupted, retain the partial directory for inspection and use a different destination.

The trainer's signature consists of the parsed tier profile, SHA-256 of `raw/revised.jsonl`, and SHA-256 of the raw `training/run.py` bytes immediately followed by `training/core.py` bytes. The runner uses LF. The core, evaluator and tier JSON files use CRLF. The evaluator is covered by the independent lock even though it is absent from the runner's combined digest. These checks detect byte changes. They do not certify rights, training quality or authorship.

## 2. Prepare dependencies

The notebook pins eight direct packages in [requirements.txt](requirements.txt). It relies on a host-supplied CUDA-compatible PyTorch version of at least 2.6. There is no universal torch, CUDA or driver pin in the original kit. Record the exact combination with each experiment.

For a local offline setup, use a private wheel directory containing exactly one approved compatible `torch-*.whl` and the dependencies for this runtime. Use a dedicated virtual environment.

```bash
python3 -m venv "$PRIVATE/venv"
PY="$PRIVATE/venv/bin/python"
"$PY" -m pip install --no-index --find-links "$KIT/wheels" "$KIT"/wheels/torch-*.whl -r training/requirements.txt
"$PY" -m pip check
"$PY" -c 'import torch, peft, bitsandbytes, transformers; from transformers import Trainer; print(torch.__version__, torch.version.cuda, torch.cuda.is_available())'
```

An existing dedicated CUDA environment is another option. Point `PY` at its Python executable, retain its compatible torch installation, install the pinned packages and repeat the checks. The launcher verifies the eight direct pins and records package versions in `runtime-versions.json`. It does not pin transitive dependencies or upload an environment report. Keep a private wheel inventory if exact reconstruction across machines matters.

## 3. Check the source and review the data

Start with Light or choose Full. Set a unique run label per experiment. Retain these shell variables and the private paths so you can resume later.

```bash
TIER=Light
RUN=review-01
JOB="$RUNS/$TIER/$RUN"
nautical_training_stage() {
    "$PY" -B training/launch.py "$WORK" "$@" --tier "$TIER" --run "$RUN" --runs "$RUNS"
}
nautical_training_stage check --plan
nautical_training_stage check
```

`--plan` verifies the source tree and describes the invocation. It does not import the ML stack or run an ML stage. The launcher defaults to offline model access. Check needs the pinned tokenizer, and the first model stage needs the pinned base weights. If the required files are missing and access is permitted, append `--allow-model-download` to the relevant stage to allow Hugging Face downloads. Existing global offline settings still apply. No training examples, predictions or weights are uploaded by this procedure.

Read `checks.json` and privately review `dataset/README.md`, `dataset/LICENSE`, `dataset/manifests/provenance.json`, `dataset/reports/retrieval_edits.json` and representative records. Review the base model terms for the exact revision. A successful check establishes schema consistency, split alignment, token lengths and label masking. It cannot resolve provenance. Record the decision in a private copy of the appropriate review template.

## 4. Smoke test and train

The following commands are for separately reviewed private work. `--approved` records an operator assertion to the original runner for one invocation. It creates no permission or license. Run each stage separately and inspect the preceding output before continuing.

```bash
nautical_training_stage smoke --approved
```

Smoke uses a CUDA GPU for 20 optimization steps. It includes four long records and a small fixed training subset. Check `smoke/results.json` for finite losses and `peak_allocated` in bytes. Check `smoke-passed.json` against the source signatures. A successful smoke run is never the starting adapter for full training.

```bash
nautical_training_stage train --approved
```

Training uses a fresh quantized base or the newest complete trusted checkpoint in `JOB/checkpoints`. The final adapter has a signature in `adapter/COMPLETE`. Use the same tier, run label, verified kit and output root to resume your own interrupted job. The upstream runner checks for the adapter, Trainer state, optimizer, scheduler and RNG state before resuming. Do not resume untrusted checkpoint files. Never launch two writers against one run. For a new experiment, change `RUN` and recompute `JOB`.

## 5. Evaluate before freezing an export

For an already-served tuned BNB4 or GGUF model, use the [private HTTP evaluator](HTTP_EVALUATION.md) to score original gold-prefix requests without loading a second copy of the model. The original adapter evaluation process follows here.

Each pass uses a fresh CUDA process. Compare the baseline, tuned and menu-order robustness runs. Review the per-turn details privately before selecting an adapter. Repeating an evaluation with the same flags replaces that evaluation's reports.

```bash
nautical_training_stage validation --baseline --approved
nautical_training_stage validation --approved
nautical_training_stage validation --reshuffle --approved
```

The reports are `validation-base.json`, `validation-tuned.json` and `validation-tuned-reshuffled.json`. The adjacent `*.turns.jsonl` files contain generated and expected turns and must stay private. The evaluator uses teacher-provided histories and never executes proposed operations. Each validation pass generates 520 answers. Review unsupported claims, invented versions, argument errors and false approvals separately from the aggregate scores.

After freezing the selected model and evaluation plan, run the held-out test once.

```bash
nautical_training_stage test --approved
```

The held-out run scores 786 assistant turns and produces `test-tuned.json` and private turn records. Do not tune prompts, adapters or thresholds against that test set.

## 6. Merge and optionally quantize

CPU merge uses the pinned base plus the completed adapter and requires enough host RAM and free disk for a separate FP16 export. Quantization is a distinct CUDA stage that creates an NF4 export. Both keep earlier artifacts intact. Their destination directories must be absent.

If PEFT requests an `offload_dir` during adapter loading even though the entire base fits on the CPU, use `nautical_training_stage merge --pin-merge-cpu --approved` for the merge invocation below. This keeps adapter placement on the same CPU as the base for that process. It rechecks the supplied source files and runs them unchanged. The additional option does not reduce the RAM required for the merged weights. Keep any interrupted output separate and verify the destination is unused before retrying.

```bash
nautical_training_stage merge --approved
"$PY" -B training/verify_export.py "$JOB/merged" --tier "$TIER" --format merged

nautical_training_stage quantize --approved
"$PY" -B training/verify_export.py "$JOB/bnb4" --tier "$TIER" --format bnb4
```

The launcher also verifies the merged source before quantizing and each new export after the stage completes. It writes a separate `JOB/bnb4-origin.json` binding the source and result inventories. Keep that receipt with the private run. The original quantizer reloads the saved model in Transformers and checks finite logits. A successful reload cannot establish vLLM compatibility, model quality, latency or desktop VRAM headroom. [The GGUF path](EXPORT.md) starts from this same merged source in a separate CPU environment.

## 7. Hand off one verified export privately

For an existing [Colab run](COLAB.md), locate `MyDrive/Nautical-private-runs/TIER/RUN` in the example layout. Cell 12 copies one export at a time. For local verification, copy only the needed artifacts into a fresh private directory outside the checkout. Set `JOB` to that directory and keep the original job intact.

For a paired build, retain `JOB/merged/`, `JOB/bnb4/` and the adjacent `JOB/bnb4-origin.json` from the same run. Cell 12 leaves the receipt in the original job. Preserve both `inventory_sha256` values independently and compare them after transfer. Continue with [the paired workflow](EXPORT.md). If you have only the completed adapter, follow its standalone adapter route.

Choose `KIND=merged` or `KIND=bnb4`. Use a fresh private destination and keep the original export unchanged.

```bash
KIND=bnb4
DEST="$PRIVATE/handoff/$TIER-$RUN-$KIND"
"$PY" -B training/verify_export.py "$JOB/$KIND" --tier "$TIER" --format "$KIND"
"$PY" -B tools/import_export.py "$JOB/$KIND" "$DEST"
"$PY" -B training/verify_export.py "$DEST" --tier "$TIER" --format "$KIND"
```

The static verifier checks manifest digests, membership, tier, profile, raw/code signatures, provider, declared precision, quantization metadata, tensor bounds and shard-index consistency. It never loads a model. Compare `inventory_sha256` with the separately retained value. Matching hashes cannot prove the weights were trained as claimed. Pass only the verified export directory to a local runtime operator. Leave the dataset, training job, adapter and evaluation logs in the private workspace. No automatic installation or publication occurs.

## Test the handoff alone

```bash
python3 -B -m unittest discover -s training/tests -v
```

Tests use synthetic byte strings, tiny mock archives and in-memory tensor layouts. They require no dataset, notebook, model, GPU, network or training dependencies. The source references are checked against the pinned upstream member hashes after reconstructing their original line endings.
