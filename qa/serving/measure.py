#!/usr/bin/env python3
"""Measure one local Nautical endpoint with fixed public prompts. No tool calls."""
import argparse
import http.client
import json
import statistics
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

CLOCK = time.monotonic
MAX_BYTES = 512 * 1024
GPU_COMMANDS = ("/usr/bin/nvidia-smi", "/usr/lib/wsl/lib/nvidia-smi")


def memory_mib():
    try:
        rows = Path("/proc/meminfo").read_text(encoding="ascii").splitlines()
        return next(int(x.split()[1]) // 1024 for x in rows if x.startswith("MemAvailable:"))
    except (OSError, ValueError, IndexError, StopIteration):
        return None


def gpu_sample(binary):
    result = subprocess.run(
        [binary, "-i", "0", "--query-gpu=memory.used,memory.total",
         "--format=csv,noheader,nounits"],
        timeout=4, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
    )
    used, total = map(int, result.stdout.strip().split(","))
    if not 0 <= used <= total or total <= 0:
        raise ValueError("Invalid GPU memory counters")
    return used, total


@contextmanager
def sampler(enable_gpu):
    binary = next((s for s in GPU_COMMANDS if Path(s).is_file()), None)
    if enable_gpu and not binary:
        raise ValueError("nvidia-smi was not found")
    stats = {"ram_available_start_mib": memory_mib()}
    stopped = threading.Event()
    if enable_gpu:
        used, total = gpu_sample(binary)
        stats.update(gpu_device=0, gpu_total_mib=total, gpu_start_mib=used,
                     gpu_sampled_peak_mib=used, gpu_samples=1, gpu_sample_errors=0)

    def monitor():
        while not stopped.is_set():
            available = memory_mib()
            if available is not None:
                key = "ram_minimum_available_mib"
                stats[key] = min(available, stats.get(key, available))
            if enable_gpu:
                try:
                    used, total = gpu_sample(binary)
                    if total != stats["gpu_total_mib"]:
                        raise ValueError("Device changed")
                    stats["gpu_samples"] += 1
                    stats["gpu_sampled_peak_mib"] = max(used, stats["gpu_sampled_peak_mib"])
                except (OSError, ValueError, subprocess.SubprocessError):
                    stats["gpu_sample_errors"] += 1
            stopped.wait(0.35)

    worker = threading.Thread(target=monitor, daemon=True)
    worker.start()
    try:
        yield stats
    finally:
        stopped.set()
        worker.join(5)


def prompt(long, index):
    task = "Explain, in five short sentences, how Arch Linux packages and their dependencies work."
    if long:
        # Different first lines avoid cross-request prompt-cache hits on the long filler.
        rows = [f"Report {index} follows. These are fictional sample values."]
        rows += [f"Record {n}: package sample-{n} is present with two dependencies."
                 for n in range(1, 146)]
        task = "\n".join(rows) + "\n\n" + task
    return task


def consume(stream, started, timeout):
    first = None
    last = None
    usage = {}
    total = 0
    while True:
        line = stream.readline(65537)
        now = CLOCK()
        if now - started > timeout:
            raise TimeoutError("The response exceeded the time limit")
        if not line:
            raise ValueError("Incomplete stream")
        total += len(line)
        if total > MAX_BYTES or len(line) > 65536:
            raise ValueError("Stream size exceeded")
        if not line.startswith(b"data:"):
            continue
        text = line[5:].strip()
        if text == b"[DONE]":
            break
        obj = json.loads(text)
        if not isinstance(obj, dict) or "error" in obj:
            raise ValueError("Invalid stream event")
        if isinstance(obj.get("usage"), dict):
            usage = obj["usage"]
        for part in obj.get("choices", []):
            value = part.get("delta", {}).get("content")
            if isinstance(value, str) and value:
                if first is None:
                    first = now
                last = now
    if first is None:
        raise ValueError("The model produced no text")

    def count(key):
        val = usage.get(key)
        return val if type(val) is int and val > 0 else None

    n = count("completion_tokens")
    # One event can carry multiple tokens. Use end-to-end speed from reported counts.
    elapsed = now - started
    return {"first_text_seconds": round(first - started, 4),
            "elapsed_seconds": round(elapsed, 4),
            "last_text_seconds": round(last - started, 4),
            "prompt_tokens": count("prompt_tokens"), "completion_tokens": n,
            "end_to_end_tokens_per_second": round(n / elapsed, 2) if n and elapsed > 0 else None}


def run(port, seconds, long, index):
    body = {"model": "nautical", "stream": True, "temperature": 0,
            "stream_options": {"include_usage": True}, "max_tokens": 96,
            "messages": [{"role": "user", "content": prompt(long, index)}]}
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=seconds)
    try:
        started = CLOCK()
        conn.request("POST", "/v1/chat/completions", json.dumps(body),
                     headers={"Content-Type": "application/json", "Connection": "close"})
        with conn.getresponse() as response:
            if response.status != 200 or response.getheader("Content-Type", "").split(";")[0] != "text/event-stream":
                raise ValueError(f"Expected streaming HTTP 200, received {response.status}")
            return consume(response, started, seconds)
    finally:
        conn.close()


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("--port", type=int, default=8787)
    args.add_argument("--runs", type=int, choices=range(1, 7), default=2)
    args.add_argument("--gpu", action="store_true", help="Sample GPU 0 with nvidia-smi")
    args.add_argument("--long", action="store_true", help="Also include longer simulated reports")
    args.add_argument("--timeout", type=int, default=180)
    opt = args.parse_args()
    if not 1 <= opt.port <= 65535 or not 5 <= opt.timeout <= 600:
        args.error("Expected port 1..65535 and timeout 5..600")
    tests = {}
    try:
        with sampler(opt.gpu) as memory:
            for long in ([False, True] if opt.long else [False]):
                rows = [run(opt.port, opt.timeout, long, i) for i in range(opt.runs)]
                tests["long" if long else "short"] = {
                    "measurements": rows,
                    "median_first_text_seconds": round(statistics.median(
                        r["first_text_seconds"] for r in rows), 4)}
    except (OSError, ValueError, TypeError, AttributeError, subprocess.SubprocessError,
            RecursionError, http.client.HTTPException) as exc:
        # Never print the body, model output or untrusted server headers.
        print("Measurement failed. Check the local model, streaming API and device counters.",
              type(exc).__name__, file=sys.stderr)
        return 1
    print(json.dumps({"schema": "nautical-serving-v1", "tests": tests, "memory": memory}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
