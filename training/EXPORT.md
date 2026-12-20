# Prepare a paired distro model

**Private evaluation only.** Each tier uses a single, verified FP16 merge. The v2.1 trainer makes the vLLM bitsandbytes NF4 directory. The pinned llama.cpp converter and quantizer make a separate GGUF from FP16. No training, new dataset generation or upload is required. The source records' generation rights remain provisional. Review the exact base terms and your authority for each use. The commands below confer no rights to distribute models or images.

Run one block at a time from the repository root in Bash on x86-64 Linux. Use an ordinary account for conversion and verification. The last step is for a disposable Arch image builder only.

These inputs must match the v2.1 source lock. The [shipped release](../docs/release.md) used Q8_0 for Light from v2 and Q6_K for Full from v2.1. The original v2 Light run has a different code signature. Preserve its original artifacts and verification records separately. A new Light build here uses the v2.1 recipe.

| What you have | Where to start |
| --- | --- |
| Checked v2.1 job with a completed adapter | Set the original `RUNS`, `TIER` and `RUN` and run the merge in step 2. |
| Standalone adapter with `COMPLETE` | Follow the fresh-job import in step 2. |
| Checked FP16 merge | Use the fresh-job merge import in step 2 and skip the merge command. |
| Matching FP16 and NF4 directories | Set up step 1 and retain the matching upstream license. Follow the direct export route in step 2. This route needs no private training kit, CUDA or training records. |
| Only an NF4 directory | Recover the corresponding FP16 merge or approved adapter. The GGUF path always starts from FP16. |

The converter stages are independent. Running `--plan` in place of `--approved` verifies inputs without invoking conversion, copying files or creating a destination. Reading large model files for hashes can still take time. The launcher has its own `--plan` for inspecting the stage and source lock.

## 1. Choose a tier and a private work area

```bash
umask 077
TIER=Light                     # or Full
ROLE="$(printf '%s' "$TIER" | tr '[:upper:]' '[:lower:]')"
PRIVATE="$(mktemp -d ../nautical-export.XXXXXXXX)"
PRIVATE="$(cd "$PRIVATE" && pwd -P)"
LLAMA="$PRIVATE/llama.cpp"
BUILD="$PRIVATE/llama-build"
F16="$PRIVATE/$ROLE-f16"
LICENSE="$PRIVATE/$ROLE-LICENSE"
THREADS=4
```

The [trainer lock](source.lock.json) and [export lock](export.lock.json) select the public inputs. Keep upstream notices byte-for-byte, including their line endings. The actual license texts require review for the intended use.

| Tier | Exact upstream snapshot | License file SHA-256 | GGUF selection |
| --- | --- | --- | --- |
| Light | [Qwen2.5-3B-Instruct](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/tree/aa8e72537993ba99e69dfaafa59ed015b17504d1) | `ef52482bb785733093dc9a2e8edd8e764c77d12d8e9d8f10a80c9b547d32d0f9` | Q8_0 candidate. Q4_K_M is available for separate comparison. |
| Full | [Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/tree/a09a35458c702b33eeacc393d103063234e8bc28) | `832dd9e00a68dd83b3c3fb9f5588dad7dcf337a0db50f7d9483f310cd292e92e` | Q6_K shipped. Compare Q5_K_M and Q6_K for a new run. |

Allow for the base cache, merged model, NF4, F16 GGUF, each compression candidate, a transfer copy and the separate signed payload. Approximate planning figures follow. Actual demand varies with the environment, chosen candidates and copies retained.

| Resource | Light | Full |
| --- | --- | --- |
| Approximate FP16 weights per copy | 6–7 GB | 15–16 GB |
| Suggested free working disk before staging | 60 GB | 120 GB |
| Host RAM for merge and conversion | 16–32 GB | 32–64 GB |
| CUDA VRAM to budget for NF4 conversion and reload | 8–12 GB | 16 GB or more |

These estimates cover export. Runtime memory requirements depend on the selected backend and context. A four-thread CPU conversion is a reasonable starting point. The trainer's merge uses host RAM. Its NF4 stage alone requires CUDA for this path. Run one resource-heavy stage at a time. Separate scratch space is needed for building the distro.

## 2. Obtain verified FP16 and NF4 exports

**Direct export route.** For a [Colab export](README.md#7-hand-off-one-verified-export-privately), set `JOB` to the private local directory containing `merged/`, `bnb4/` and `bnb4-origin.json`. Check both reported `inventory_sha256` values against your original records before continuing.

```bash
MERGED="$JOB/merged"
BNB="$JOB/bnb4"
python3 -B training/verify_export.py "$MERGED" --tier "$TIER" --format merged
python3 -B training/verify_export.py "$BNB" --tier "$TIER" --format bnb4
```

Set `LICENSE` to a regular copy of the exact upstream license in step 1 and continue at step 3. The trainer instructions below cover missing exports.

For the original trainer, set `WORK` to your verified [v2.1 workspace](README.md#1-hydrate-a-fresh-local-workspace). For a fresh workspace, set `KIT` to the private folder containing the original zip and run this block. The trainer calculates its source signature at startup, so its merge and NF4 stages require the private kit even with a completed adapter. No training stage is invoked here.

```bash
WORK="$PRIVATE/workspace"
python3 -B training/handoff.py hydrate "$KIT/Nautical-v2.1.zip" "$WORK"
python3 -B training/handoff.py verify "$WORK"
```

The reference local environment used CPython 3.12.16, torch 2.9.1+cu128, a CUDA 12.8 wheel runtime, NumPy 2.5.5 and safetensors 0.8.0. The direct package pins are in [requirements.txt](requirements.txt). These are observed versions. Recheck compatibility with your driver and keep a private inventory of the exact wheels. A new isolated training environment can be prepared from public wheels if authorized and available.

```bash
python3.12 -m venv "$PRIVATE/trainer-env"
PY="$PRIVATE/trainer-env/bin/python"
"$PY" -m pip install --index-url https://download.pytorch.org/whl/cu128 'torch==2.9.1'
"$PY" -m pip install -r training/requirements.txt 'numpy==2.5.5' 'safetensors==0.8.0'
"$PY" -m pip check
```

To prefetch public weights for a merge, use an isolated cache and the pinned revision. This optional network step downloads the tokenizer, safetensors and license only. Leave it out if the cache is already populated. A preexisting merged export needs just the pinned tokenizer for the trainer's NF4 step. Remove the safetensors pattern for that case.

```bash
export HF_HOME="$PRIVATE/hf"
"$PY" -B - "$TIER" "$LICENSE" <<'PY'
import hashlib, json, sys
from pathlib import Path
from huggingface_hub import snapshot_download
tier, license_path = sys.argv[1:]
profile = json.loads(Path("training/source.lock.json").read_bytes())["profiles"][tier]
snapshot = Path(snapshot_download(
    repo_id=profile["id"], revision=profile["revision"],
    allow_patterns=["*.json", "*.safetensors", "merges.txt", "*.jinja", "LICENSE"],
))
body = (snapshot / "LICENSE").read_bytes()
expected = json.loads(Path("training/export.lock.json").read_bytes())["tiers"][tier]["license_sha256"]
if hashlib.sha256(body).hexdigest() != expected:
    raise SystemExit("Unexpected upstream license")
with open(license_path, "xb") as output:
    output.write(body)
PY
```

If you already have the license, set `LICENSE` to a regular private copy from the exact revision. With both exports already available, you can save just the matching [Light license](https://huggingface.co/Qwen/Qwen2.5-3B-Instruct/resolve/aa8e72537993ba99e69dfaafa59ed015b17504d1/LICENSE) or [Full license](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/resolve/a09a35458c702b33eeacc393d103063234e8bc28/LICENSE). The bundler checks the file again. Keep the same `HF_HOME` for later launcher invocations.

For a fresh import, use a unique label. For an existing checked run, replace the first two assignments with its original values and define the same helper. The launcher uses `RUNS/TIER/RUN` and refuses occupied merge and quantization directories.

```bash
RUNS="$PRIVATE/runs"
RUN=export-01
JOB="$RUNS/$TIER/$RUN"
nautical_export_stage() {
    "$PY" -B training/launch.py "$WORK" "$@" --runs "$RUNS" --run "$RUN" --tier "$TIER"
}
```

Run the check and one import only for a fresh job. With an existing checked adapter, skip to the merge.

```bash
nautical_export_stage check
```

For a standalone adapter, set `ADAPTER` to its directory and run the next block. The importer checks the completed kit signature, base model, LoRA configuration and tensor headers. It copies only `adapter_config.json`, `adapter_model.safetensors` and `COMPLETE`. The signature describes the kit. It cannot establish who trained those weights. Use your own trusted adapter.

```bash
"$PY" -B training/export_pair.py seed --tier "$TIER" --job "$JOB" --adapter "$ADAPTER" --plan
"$PY" -B training/export_pair.py seed --tier "$TIER" --job "$JOB" --adapter "$ADAPTER" --approved
```

For either an imported or an existing adapter, run the original CPU safe merge.

```bash
nautical_export_stage merge --approved
```

If starting from a standalone merged model, skip the adapter and merge blocks. Set `EXISTING_MERGED` and import the checked files to the fresh job.

```bash
"$PY" -B training/export_pair.py seed --tier "$TIER" --job "$JOB" --merged "$EXISTING_MERGED" --approved
```

The NF4 stage uses the selected GPU, saves 3 GB or smaller shards where possible, loads the result back into Transformers and checks finite logits. The launcher writes `JOB/bnb4-origin.json` after validating the two inventories. Keep it outside the model folder.

```bash
MERGED="$JOB/merged"
BNB="$JOB/bnb4"
"$PY" -B training/verify_export.py "$MERGED" --tier "$TIER" --format merged
nautical_export_stage quantize --approved
"$PY" -B training/verify_export.py "$BNB" --tier "$TIER" --format bnb4
```

## 3. Prepare the pinned CPU tools

Use a clean checkout of [llama.cpp at fdbe493884ea993bd5caf510827fc8acf5d29b3c](https://github.com/ggml-org/llama.cpp/tree/fdbe493884ea993bd5caf510827fc8acf5d29b3c). The public preparation commands require Git, CMake, a C/C++ build toolchain and Python 3.12. A pre-provisioned checkout and build also work. The source check verifies HEAD, the converter SHA-256 and the combined fingerprint of 168 selected converter, GGUF and quantization sources. It does not certify the rest of a local build toolchain. Obtain source and binaries from a trusted location.

```bash
REV=fdbe493884ea993bd5caf510827fc8acf5d29b3c
git init "$LLAMA"
git -C "$LLAMA" fetch --depth=1 https://github.com/ggml-org/llama.cpp.git "$REV"
git -C "$LLAMA" checkout --detach FETCH_HEAD
python3 -B training/export_pair.py tools --llama-src "$LLAMA"
```

Use a dedicated CPU environment. This keeps the converter's PyTorch selection separate from the trainer. The [converter pins](requirements-converter.txt) target Python 3.12 and the verified checkout supplies its own `gguf-py`. Capture your wheels and compiler versions for future comparisons.

```bash
python3.12 -m venv "$PRIVATE/converter-env"
CPU="$PRIVATE/converter-env/bin/python"
"$CPU" -m pip install --index-url https://download.pytorch.org/whl/cpu 'torch==2.11.0'
"$CPU" -m pip install -r training/requirements-converter.txt
"$CPU" -m pip check
```

Only the quantizer target is needed. Keep `CMakeCache.txt` alongside the out-of-tree build. The export helper checks its source location and records the binary's SHA-256.

```bash
cmake -S "$LLAMA" -B "$BUILD" -DCMAKE_BUILD_TYPE=Release \
    -DBUILD_SHARED_LIBS=OFF -DGGML_NATIVE=OFF -DGGML_CUDA=OFF \
    -DLLAMA_BUILD_COMMON=ON -DLLAMA_BUILD_TOOLS=ON \
    -DLLAMA_BUILD_TESTS=OFF -DLLAMA_BUILD_EXAMPLES=OFF -DLLAMA_BUILD_SERVER=OFF
cmake --build "$BUILD" --target llama-quantize --parallel "$THREADS"
QUANTIZER="$BUILD/bin/llama-quantize"
"$CPU" -B training/export_pair.py tools --llama-src "$LLAMA" --quantizer "$QUANTIZER"
```

## 4. Convert FP16 once and compare selected GGUFs

Set `MERGED` and `BNB` to the original flat directories if you skipped step 2. No upstream base or private dataset is accessed during these stages. Converter subprocesses receive a scratch home directory, offline Hugging Face settings and an empty CUDA device selection.

```bash
"$CPU" -B training/export_pair.py f16 --tier "$TIER" --merged "$MERGED" \
    --llama-src "$LLAMA" --threads "$THREADS" --out "$F16" --approved
```

This invokes `convert_hf_to_gguf.py MERGED --outtype f16 --outfile FILE`. Each compression uses `llama-quantize FILE OUTPUT TYPE THREADS`. Both commands use the verified inputs. The helper avoids re-quantizing a previously compressed model.

```bash
nautical_compress_candidate() {
    "$CPU" -B training/export_pair.py compress --tier "$TIER" --f16 "$F16" \
        --llama-src "$LLAMA" --quantizer "$QUANTIZER" --threads "$THREADS" \
        --type "$1" --out "$PRIVATE/$ROLE-$1" --approved
}
if [ "$TIER" = Light ]; then
    nautical_compress_candidate Q8_0
    CHOICE=Q8_0
else
    nautical_compress_candidate Q5_K_M
    nautical_compress_candidate Q6_K
fi
```

For Full, evaluate both candidates with the [validation procedure](HTTP_EVALUATION.md), then set `CHOICE=Q5_K_M` or `CHOICE=Q6_K` based on the reviewed results. Each candidate lives in `$PRIVATE/$ROLE-$CHOICE/$ROLE.gguf`. Check the selected BNB4 export in vLLM and the selected GGUF in llama-server. Record server versions, effective context, responsiveness, memory headroom, behavior and regressions. Keep held-out results separate until the selection is frozen. Static verification cannot demonstrate inference or quality.

## 5. Pair the files and verify the handoff

The bundler checks both source inventories, kit profile, tokenizer hash, chat template hash, Qwen geometry and the tier-specific license. GGUF checks include header bounds, expected storage type, layer coverage, tensor extents and a full file digest. The NF4 copy uses [the existing private importer](../tools/import_export.py).

The bundler looks for `bnb4-origin.json` beside the `bnb4` directory. For a relocated receipt use `--origin FILE`. Stop on any mismatch. An older verified v2.1 run that never produced a receipt requires private review of the original run before an operator can attest its origin with `--attest-same-merge`. The result records that distinction. Matching architectures and tokenizers cannot prove that two weights came from the same adapter.

```bash
: "${CHOICE:?Choose a reviewed quantization first}"
GGUF="$PRIVATE/$ROLE-$CHOICE"
PAIR="$PRIVATE/$ROLE-$CHOICE-pair"
python3 -B training/export_pair.py bundle --tier "$TIER" \
    --bnb4 "$BNB" --gguf "$GGUF" --license "$LICENSE" --out "$PAIR" --approved
```

The printed `receipt_sha256` is the digest of `provenance.json`. Preserve it separately through a trusted channel.

Transfer only the new `PAIR` directory. Its exact children are `bnb4/`, `light.gguf` or `full.gguf`, `LICENSE` and `provenance.json`. The archive, adapter, merge, F16 intermediate, optimizer, prompts, private turn files and training logs stay behind. On the receiving machine set `PAIR` to the transferred directory and `RECEIPT_SHA256` to the separately retained value.

```bash
python3 -B training/export_pair.py verify --tier "$TIER" \
    --directory "$PAIR" --receipt-sha256 "$RECEIPT_SHA256"
```

For a private trial on installed Nautical, stop here after verification. Register `PAIR/bnb4` and `PAIR/light.gguf` or `PAIR/full.gguf` under separate unused aliases as described in [Try your own fine-tune](../docs/assistant-use.md#try-your-own-fine-tune). The pair directory alone resolves to its GGUF. The files stay in place.

## 6. Hand off to the existing signer

Only after a successful receiver check and approval for this private image build, run [build/model.sh](../build/model.sh) in the designated disposable x86-64 Arch builder as root. It signs the profile manifest and creates local builder signing material when needed. Check the relevant fingerprint independently. This step changes builder output, never the installed workstation. Use a fresh destination for the selected profile.

```bash
(
    set -euo pipefail
    : "${NAUTICAL_WORK:?Set the disposable builder work directory}"
    case "$TIER" in Light) ROLE=light ;; Full) ROLE=full ;; *) exit 2 ;; esac
    python -B training/export_pair.py verify --tier "$TIER" \
        --directory "$PAIR" --receipt-sha256 "$RECEIPT_SHA256"
    PAYLOAD="$NAUTICAL_WORK/payload/nautical"
    for file in "$PAYLOAD/models/$ROLE" "$PAYLOAD/models/$ROLE.gguf" \
                "$PAYLOAD/models/$ROLE.sha256" "$PAYLOAD/models/$ROLE.sha256.sig" \
                "$PAYLOAD/notices/$ROLE-LICENSE"; do
        if [ -e "$file" ] || [ -L "$file" ]; then
            echo 'Existing profile detected. Choose a fresh builder work directory.' >&2
            exit 1
        fi
    done
    export NAUTICAL_WORK
    bash build/model.sh "$ROLE" "$PAIR/bnb4" "$PAIR/$ROLE.gguf" "$PAIR/LICENSE"
    cd "$PAYLOAD/models"
    sha256sum --strict --check "$ROLE.sha256"
    gpgv --keyring "$NAUTICAL_WORK/keyring/nautical.gpg" "$ROLE.sha256.sig" "$ROLE.sha256"
)
```

Keep the private receipt with the [model review card](cards/LIGHT.md) or [Full review card](cards/FULL.md). The signer records installation hashes and runtime metadata separately. A signed profile authorizes no public release.

## Failures and reruns

- Stage destinations must be absent. A failed process leaves an incomplete private directory for review. Choose a new output name, or a fresh checked run for trainer stages.
- Reuse a verified F16 directory to compare new GGUF candidates. Compress each into its own directory. Never edit the locked source, copied inputs, receipts or manifests to silence a mismatch.
- If a license, version, geometry, provenance or digest check fails, recover the trusted source or rebuild the affected branch. The locks and receipts establish consistency relative to trusted digests. They cannot establish authorship, data rights or identical numerical outputs across hardware.
- Run `python3 -B -m unittest discover -s training/tests -p test_export_pair.py -v` to exercise the complete handoff with synthetic files. The fixture converter creates tiny binary layouts in a temporary directory. It never starts a model.

## GGUF control markers in new exports

Both existing Qwen2.5 GGUF downloads contain a literal `</s>` with type NORMAL at token 128247. The runtime overrides this type when loading. The signed catalog continues to identify the original files.

At conversion and quantization, `export_pair.py` locates the literal by value and sets its type to CONTROL on the private staging file before validation and hashing. The Qwen EOS ID, chat template and tensors stay unchanged. Check for the absence of the warning and retest chat and stop behavior when qualifying a new export. Keep the original releases and receipts intact.
