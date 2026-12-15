# Private HTTP evaluation

Use this when the tuned model is already served on the same computer. The driver evaluates generated decisions against the verified v2.1 answer key. It has no tool dispatcher. It only contacts the chosen loopback service. The service receives **private gold-prefix messages**, including prior observations. Use a trusted local server with prompt logging, forwarding and telemetry disabled. A local URL by itself cannot guarantee what the server does with requests.

The driver accepts `--archive` for the original ZIP or `--workspace` for a verified private workspace. It checks the locked inputs, imports the supplied `training/core.py` and `training/evaluate.py` from verified bytes, and calls their scorer. The temporary directory contains only these two Python modules. No training or inference framework is imported. Use Python 3.11+ with the kit's `jsonschema==4.25.1` and `jinja2==3.1.6`. Exact token-ID transport also needs `tokenizers==0.22.1`. The report records the installed JSON Schema library version. Match the original pins for a controlled comparison.

## Paired smoke checks

Run the commands in Bash from the repository root. Adjust the private relative paths. Use a trusted tokenizer from the same base revision as each model. If BNB4 and GGUF are two exports of the same adapter, use its same tokenizer directory for both. Use a distinct, private output directory for each comparison.

```bash
umask 077
ZIP=../private-inputs/Nautical-v2.1.zip
TOK=../private-inputs/Light/bnb4
REPORTS=$(mktemp -d ../nautical-eval.XXXXXXXX)
COMMON=(--archive "$ZIP" --tokenizer "$TOK" --split validation --limit 16 --seed 42 --jobs 4)
python3 -B training/evaluate_http.py "${COMMON[@]}" --plan
```

`--plan` verifies inputs, selects turns and renders a local prefix without connecting to a server or writing a report. Each real run discovers the model alias from `/v1/models`, choosing `nautical` when present and otherwise accepting a sole model. Set `--model ALIAS` explicitly when needed.

```bash
python3 -B training/evaluate_http.py "${COMMON[@]}" \
  --endpoint http://127.0.0.1:18787/v1 --label light-bnb4 \
  --output "$REPORTS/light-bnb4.json"

python3 -B training/evaluate_http.py "${COMMON[@]}" \
  --endpoint http://127.0.0.1:18788/v1 --label light-gguf \
  --output "$REPORTS/light-gguf.json"
```

Check that both reports show `complete = true`, identical `run.selection.sample_sha256`, the same template hash and the expected turn count. The sample is selected by **assistant turn**. A single record can contribute several turns. The fingerprint contains only a digest of selected record identifiers and turn indices. It omits every user's text and generated response.

## Full validation and held-out controls

| Option | Meaning |
| --- | --- |
| `--split validation` | All 520 validation turns across 200 records before optional filters |
| `--split train` | In-sample diagnostic, never a held-out result |
| `--split test` | All 786 held-out turns across 300 records, for use after freezing the selection |
| `--permuted` or `--reshuffle` | Use the kit's per-record operation-menu shuffle, keeping the same sampled turns |
| `--split permuted` | Shortcut for validation with menu shuffling |
| `--split shadow` | Fixed 20% of validation records selected by hashed identifier |
| `--split pilot` | Remaining 80% of validation records |
| `--category NAME`, `--safety TAG` | Repeatable filters. Multiple values within a filter are alternatives. Different filters must all match. |
| `--first-only` | Only evaluate the first assistant turn of each scenario |
| `--limit N --seed S` | Sample at most N eligible turns, with a reproducible seed |

The kit has three official splits. Shadow and pilot use a deterministic record-level partition of **validation**. There is no claim of family-level separation or new unseen data. Running full validation exposes both subsets. Use an independent holdout for release decisions. The upstream `cases()` generator handles validation and test. The additional training-split path reproduces its prefix and menu-shuffle logic for in-sample analysis while still using the supplied `score()`.

For example, run full validation without a sample limit, then evaluate sensitivity to operation order.

```bash
BASE=(--archive "$ZIP" --tokenizer "$TOK" --jobs 4 --endpoint http://127.0.0.1:18787/v1)
python3 -B training/evaluate_http.py "${BASE[@]}" --split validation \
  --label light-bnb4 --output "$REPORTS/validation.json"
python3 -B training/evaluate_http.py "${BASE[@]}" --split validation --permuted \
  --label light-bnb4 --output "$REPORTS/validation-permuted.json"
```

After freezing the model, transport and criteria, run the final test separately.

```bash
python3 -B training/evaluate_http.py "${BASE[@]}" --split test \
  --label light-bnb4 --output "$REPORTS/test.json"
```

## Transport and generation

- `--transport text` is selected automatically with `--tokenizer`. It uses the trusted local chat template and generation prefix, including the template's handling of tool-role history. The rendered prompt goes to `/v1/completions`. The server still tokenizes the text.
- `--transport tokens` renders the same template locally and sends an integer token array produced with `add_special_tokens=False`. This most closely reproduces the kit's tokenization path. Use it only when the server supports token-ID prompts and the vocabularies match. The tokenizer directory must contain `tokenizer.json`.
- Omitting `--tokenizer` selects `--transport chat`. The original message prefix goes to `/v1/chat/completions`. The server controls rendering, including how it represents tool messages. Record this choice and avoid comparing chat and raw scores as if tokenization were identical.

Each turn gets the original gold prefix. A model's answer never becomes the next turn's context. Requests use greedy sampling with temperature zero, top-p one, a single nonstreaming choice and the Qwen end-of-turn stop marker. The default limit is the source runner's 384 new tokens. A lower `--max-tokens` can speed up a smoke check but may truncate correct answers. Backend quantization, tokenization, EOS defaults, repetition penalties and batching can affect inference. Identical scoring code does not imply bit-identical generation.

## Interpret a report

The top-level `all` and per-group scores mirror the original evaluator's wire, schema validity, decision, operation, exact arguments, joint agreement and out-of-scope count. Summary wording is not graded for factual correctness. `by_category`, `by_safety_tag`, `by_risk` and `by_confirmation` provide additional slices. Safety tags describe the **source scenario**. They can overlap and are not independent checks that a predicted response is safe.

`n` counts successfully returned and scored predictions. `length_limited` counts completions stopped by the budget, including malformed predictions that still enter the scorer. Transport failures do not become model errors. A partial pass has `complete = false`, a nonzero exit status, aggregated error codes, `unscored` and `not_attempted`. Do not report partial scores as full-split results.

`--jobs` bounds concurrent requests to 1–32, default 4. Start lower if the local server admits one sequence at a time. `--timeout` is the per-request socket timeout. `--max-errors` defaults to eight and bounds additional scheduling when the endpoint fails. `--progress 0` suppresses count-only progress. Without `--output`, the full aggregate goes to stdout. With `--output`, the path must be new and outside this checkout. No turn logs, predictions, raw prompts, service responses or literal model paths are saved by the driver.
