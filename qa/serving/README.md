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

## Export a private review for the UI

From the repository root, use Python 3.10 or newer and choose a new output file. Keep private reports outside the checkout. This step reads ten fixed local files and runs no inference, hardware queries or network requests.

```sh
python -IB qa/serving/summary.py --reports ../Serving-01 --output ../summary.json
python -IB -m unittest discover -s qa/serving
```

Supply each file for both `light` and `full` in place of `{tier}`.

| Filename | Required input |
| --- | --- |
| `{tier}-bnb4-test.json` | Full `evaluate_http.py --output` aggregate for the complete test split with the original menu and no filters |
| `{tier}-challenge.json` | `training/challenge/evaluate.py --json` aggregate covering all 80 cases without endpoint failures |
| `{tier}-check.json` | Schema 1 model compatibility report |
| `timing-{tier}-warm.json` | One warm `measure.py --long` result including token counts for every request |
| `rt-{tier}-tuned-vram.csv` | Headerless rows of integer used MiB, total MiB and temperature in °C for one GPU |

The schema 1 export contains only fixed keys, numbers and booleans. The joint, unseen-tool and confirmation pairs count exact joint matches over scored turns. The separate synthetic challenge has no independent validation. Its safety count can overlap other issue types. A zero count cannot establish safety.

Timing uses every sample in each warm file. First-text latency in milliseconds, end-to-end tokens per second and completion tokens are separate medians. Two different completion lengths can yield a half-token median. Prompt lengths must agree within each group. The first CSV reading sets starting VRAM and the highest reading sets the sampled peak, including desktop usage.

Success is silent. Invalid or mismatched inputs return exit code 2 and leave existing files alone. JSON inputs are limited to 1 MiB each and CSV inputs to 8 MiB and 250,000 rows each. Labels, hashes, paths, individual results and text are excluded. Matching report identifiers help check consistency. Keep the original evidence privately to verify model identity and measurement conditions.
