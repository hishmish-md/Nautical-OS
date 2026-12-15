#!/usr/bin/env bash
# Only use on a disposable Arch host. Installed paths match the destination.
set -euo pipefail
source "$(dirname "$0")/vars.sh"
source "$SRC/build/signing.sh"
sign_init
prefix=/opt/nautical/runtime
export UV_PYTHON_INSTALL_DIR="$prefix/python"
export UV_HTTP_TIMEOUT=300 UV_CONCURRENT_DOWNLOADS=4 UV_LINK_MODE=copy
expected="$SRC/packaging/runtime/gpu-requirements.txt"
if [[ ! -x $prefix/gpu/bin/python ]]; then
    [[ ! -e $prefix/gpu ]] || { echo "Unrecognized venv, choose a clean builder." >&2; exit 1; }
    uv python install 3.12.16 --no-bin
    uv venv --managed-python --python 3.12.16 "$prefix/gpu"
    uv pip install --python "$prefix/gpu/bin/python" -r "$expected"
fi
uv pip check --python "$prefix/gpu/bin/python"
uv pip freeze --python "$prefix/gpu/bin/python" > "$WORK/gpu-frozen.txt"
diff -u "$expected" "$WORK/gpu-frozen.txt"
python - "$prefix" <<'PY'
from pathlib import Path
import os,sys
base=Path(sys.argv[1])
for p in base.rglob('*'):
    if p.is_symlink():
        if not p.resolve(strict=True).is_relative_to(base):
            raise ValueError(f'External symlink in runtime {p}')
        target=os.readlink(p)
        if os.path.isabs(target):
            link=p.with_name(p.name+'.portable')
            link.symlink_to(os.path.relpath(target,p.parent))
            os.replace(link,p)
    elif not (p.is_file() or p.is_dir()):
        raise ValueError(f'Bad runtime file {p}')
    elif p.stat().st_mode & 0o022:
        p.chmod(p.stat().st_mode & ~0o022)
PY
# Only runtime dependencies are packed. Keep build caches and user models out.
"$prefix/gpu/bin/python" -c 'from importlib.metadata import version; print(version("vllm"), version("vllm-bnb-plugin"))'
job=$(mktemp -d "$WORK/runtime.XXXXXX")
mksquashfs "$prefix" "$job/runtime.sfs" -noappend -no-progress -no-hardlinks \
  -no-xattrs -all-root -comp zstd -Xcompression-level 5 -b 1M -processors 3 -mem 768M \
  -wildcards -e 'gpu/.lock' 'python/.lock' 'python/.temp'
(
    cd "$job"
    sha256sum runtime.sfs > runtime.sfs.sha256
    sign_file runtime.sfs.sha256
)
mkdir -p "$PAYLOAD/runtime"
cp "$WORK/gpu-frozen.txt" "$job/requirements.txt"
for f in "$job/"*; do mv -f "$f" "$PAYLOAD/runtime/"; done
ls -lh "$PAYLOAD/runtime/runtime.sfs"
