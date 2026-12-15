# Offline Environment Setup & Arch Linux Packaging Guide

This guide provides exact, reproducible commands for building the isolated vLLM environments, installing the optional `llama-server` fallback, staging model checksums, and packaging `nautical-model` on **Arch Linux x86-64**.

---

## 1. Preparing Offline Wheelhouses (On a Build Host With Network)

Use a matching Python version (Python 3.12 recommended for vLLM x86-64 wheels) on an Arch Linux x86-64 build host.

### 1a. Download GPU vLLM Wheelhouse (CUDA + bitsandbytes NF4 + AWQ)

Validated stack on RTX 5060 Ti 16GB: `vllm==0.35.0`, `vllm-bnb-plugin==0.0.3`, `bitsandbytes==0.50.2`, `torch==2.14.0`:

```bash
mkdir -p /srv/nautical-wheels/gpu
python3.12 -m pip download \
  --dest /srv/nautical-wheels/gpu \
  --only-binary=:all: \
  "vllm==0.35.0" \
  "vllm-bnb-plugin==0.0.3" \
  "bitsandbytes==0.50.2" \
  "torch==2.14.0"
```

### 1b. Build or Download CPU vLLM Wheelhouse

vLLM CPU wheels are built from source for x86-64 AVX2/AVX-512 when prebuilt wheels are not published for your target Python/glibc:

```bash
mkdir -p /srv/nautical-wheels/cpu
git clone --depth 1 --branch v0.6.6 https://github.com/vllm-project/vllm.git /tmp/vllm-src
cd /tmp/vllm-src
VLLM_TARGET_DEVICE=cpu python3.12 -m pip wheel \
  --no-build-isolation \
  --wheel-dir /srv/nautical-wheels/cpu \
  .
python3.12 -m pip download \
  --dest /srv/nautical-wheels/cpu \
  --extra-index-url https://download.pytorch.org/whl/cpu \
  torch
```

---

## 2. Creating Isolated Offline Environments on Target / Distro Rootfs

These commands require **no network access** once `/srv/nautical-wheels/{gpu,cpu}` is mounted or copied into the build chroot.

### 2a. GPU vLLM Environment (`/opt/nautical/runtime/gpu/bin/vllm`)

```bash
sudo install -d -m 0755 /opt/nautical/runtime
sudo python3.12 -m venv /opt/nautical/runtime/gpu
sudo /opt/nautical/runtime/gpu/bin/pip install \
  --no-index \
  --find-links /srv/nautical-wheels/gpu \
  vllm==0.35.0 vllm-bnb-plugin==0.0.3 bitsandbytes==0.50.2 torch==2.14.0

# Verify offline executable
/opt/nautical/runtime/gpu/bin/vllm --version
```

### 2b. CPU vLLM Environment (`/opt/nautical/runtime/cpu/bin/vllm`)

```bash
sudo python3.12 -m venv /opt/nautical/runtime/cpu
sudo /opt/nautical/runtime/cpu/bin/pip install \
  --no-index \
  --find-links /srv/nautical-wheels/cpu \
  vllm

# Verify offline executable
/opt/nautical/runtime/cpu/bin/vllm --version
```

### 2c. Optional GGUF CPU Provider (`/usr/bin/llama-server`)

Install `llama.cpp` from Arch repositories (or your distro mirror) so `/usr/bin/llama-server` is available for `light.gguf`, `full.gguf`, and user-imported `.gguf` files:

```bash
sudo pacman -S --needed llama.cpp
/usr/bin/llama-server --version
```

---

## 3. Staging Model Payloads & Generating Checksums

Place validated local weights in `/var/lib/nautical/models/`:

- `/var/lib/nautical/models/light/` — `Qwen2.5-3B-Instruct` (HF `.safetensors`, no `.py` files, no `auto_map`)
- `/var/lib/nautical/models/full/` — `Qwen2.5-7B-Instruct` bitsandbytes NF4 (HF `.safetensors`)
- `/var/lib/nautical/models/light.gguf` — optional sibling GGUF for CPU fallback
- `/var/lib/nautical/models/full.gguf` — optional sibling GGUF for CPU fallback

Generate `SHA256SUMS` manifests so `nautical-model start` verifies payload integrity offline:

```bash
# For HF model directories
(cd /var/lib/nautical/models/light && sha256sum *.json *.safetensors > SHA256SUMS)
(cd /var/lib/nautical/models/full  && sha256sum *.json *.safetensors > SHA256SUMS)

# For optional sibling GGUF files
(cd /var/lib/nautical/models && sha256sum light.gguf > light.gguf.sha256)
(cd /var/lib/nautical/models && sha256sum full.gguf  > full.gguf.sha256)
```

---

## 4. Packaging `nautical-model` for Arch Linux x86-64

From the `runtime/` directory (containing `Cargo.toml`, `Cargo.lock`, `src/`, `overlay/`, and `packaging/PKGBUILD`):

```bash
# 1. Verify tests pass with locked dependencies
cargo test --locked

# 2. Build Arch package using packaging/PKGBUILD
cp packaging/PKGBUILD ./PKGBUILD
makepkg -sf
rm -f ./PKGBUILD
```

Or install manually into a distro rootfs (`$ROOTFS`):

```bash
cargo build --release --locked
install -Dm755 target/release/nautical-model "$ROOTFS/usr/bin/nautical-model"
cp -a overlay/* "$ROOTFS/"
```

### Reloading User Systemd Units After Installation

```bash
systemctl --user daemon-reload
nautical-model list
nautical-model status
```

Because `nautical-model.service` is intentionally not enabled by default, freshly booted systems start in **No-AI** mode until a user runs `nautical-model start <light|full|custom>`.
