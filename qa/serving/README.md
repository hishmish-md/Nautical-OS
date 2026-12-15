# Local serving measurements

Run this in a terminal after starting the model you want to check. The only destination is the IPv4 loopback chat endpoint. The script uses the standard library, ignores proxy settings and declines redirects. It sends a fixed package question, prints aggregate numbers and per-request timings, and discards all response text. It cannot start, stop or change the model.

```sh
python -IB qa/serving/measure.py --gpu --long
python -IB qa/serving/measure.py --runs 1
```

Use the first command on NVIDIA hardware with a context of at least 4,096 tokens. Use the second for a short CPU check. For a separately started test server, pass `--port 18787`. The served alias must be `nautical`. Requesting the GPU counter can wake a sleeping GPU. The longer prompt contains only fictional package records.

- `first_text_seconds` includes connecting, queueing and prefill through receipt of the first nonempty text event. It excludes loading the model. The first request may include initial compilation or cache effects.
- `end_to_end_tokens_per_second` divides server-reported completion tokens by request time including prefill. It is null if the server omits counts. Different response lengths, prefixes, prompt caches and context sizes affect this figure.
- `gpu_sampled_peak_mib` is the highest reported total GPU 0 usage across the requests, including the desktop and other processes. Sampling occurs about every 350 ms plus query latency. Transient peaks and startup allocations can be higher. Check `gpu_sample_errors` and `gpu_samples`.
- `ram_minimum_available_mib` covers the local Linux system. Under WSL this is the Linux VM. It excludes the rest of the host. The script does not estimate process-specific memory.

For comparisons, record the exact ISO or export digest, provider and settings alongside the output. Also record idle VRAM before starting the server, look at startup pressure and check that memory is released after stopping it. Budget sign-off needs a native graphical session with representative foreground applications.
