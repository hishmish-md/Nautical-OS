#!/usr/bin/env bash
# Runs inside the ephemeral GPU namespace. Never start a provider on the host.
set -euo pipefail
umask 077
[[ $# == 1 && ( $1 == light || $1 == full ) && $HOME == /home/pilot &&
   $(< /proc/sys/kernel/hostname) == nautical-sandbox && ! -e /mnt/c && ! -e /home/shipyard &&
   $(ip -o link show | wc -l) == 1 && -d /sys/class/net/lo && -z $(ip route show default) ]] ||
    { echo 'GPU environment check failed.' >&2; exit 1; }
log=/tmp/provider.log
model=/lab/nautical-model
command -v curl >/dev/null
# Use a fresh console image with the built-in deny-by-default package and
# service permissions. An unexpected policy file is a provisioning error.
[[ ! -e /etc/nautical/assistant-policy.toml ]] || exit 1
/lab/nautical --json status >/dev/null
echo "Checking $1 files and available graphics memory..."
# The runtime prepares and verifies a normal state file. This fresh environment
# has no user systemd instance, so only its exact manual-start path is accepted.
if "$model" start "$1" --provider vllm-gpu --context 4096 > /tmp/setup.log 2>&1 ||
   ! grep -Fq 'systemd --user session is unavailable; state saved.' /tmp/setup.log; then
    cat /tmp/setup.log >&2
    echo 'Could not prepare the GPU model. Close other GPU work or try Light.' >&2
    exit 1
fi
# shellcheck disable=SC2329
cleanup() {
    if kill -0 "$pid" 2>/dev/null; then
        kill -TERM "$pid" 2>/dev/null || true
        for _ in {1..50}; do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.2
        done
        kill -KILL "$pid" 2>/dev/null || true
    fi
    wait "$pid" 2>/dev/null || true
}
"$model" serve </dev/null >"$log" 2>&1 &
pid=$!
trap cleanup EXIT
trap 'exit 130' INT TERM HUP
echo 'Loading vLLM. A cold start may take several minutes.'
for ((seconds=0; seconds<360; seconds++)); do
    kill -0 "$pid" 2>/dev/null || break
    if curl -q -fs --noproxy '*' --max-time 2 http://127.0.0.1:8787/health >/dev/null &&
       curl -q -fs --noproxy '*' --max-time 2 http://127.0.0.1:8787/v1/models |
       python -ISB -c 'import json,sys; sys.exit(not any(item["id"] == "nautical" for item in json.load(sys.stdin)["data"]))'; then
        /lab/console "$1"
        echo 'Releasing GPU memory and closing the temporary session.'
        exit 0
    fi
    if (( seconds && seconds % 30 == 0 )); then echo 'Still waiting for the local model...'; fi
    sleep 1
done
echo 'The local GPU model did not become ready. Startup details follow.' >&2
{ grep -Ei '([Ee]rror:|[Ff]ailed (to|loading)|no such file|cannot open|unavailable|denied)' "$log" | tail -n 15 || :
  tail -n 6 "$log"
} | cut -b1-600 | LC_ALL=C tr -cd '\11\12\40-\176' >&2
exit 1
