# Review local evaluation reports

Use Python 3.10 or newer from the repository root. Select aggregate `.json` files produced by [evaluate_http.py](../evaluate_http.py) or the [synthetic challenge](../challenge/README.md). The reader uses the standard library, performs no inference and prints Markdown to stdout by default.

```powershell
python -B training/reports/summarize.py light-bnb4.json light-gguf.json
python -B training/reports/summarize.py full-test.json challenge.json --json
python -B training/reports/test_summarize.py -v
```

- Prefer the full file written by `evaluate_http.py --output`. Its abbreviated console summary lacks group breakdowns. A dash or JSON `null` means unreported or no scored examples. It never represents a perfect result.
- Check **scored**, **selected** and **eligible** turns. One record can supply multiple turns. Requests without scores and unattempted turns stay out of rates. Token-limited outputs remain scored. A completed sample can still cover only part of a split.
- Compare runs only after matching the source, sample, filters, split, operation order, token budget, transport, prompt template and tokenizer where available. Chat templates are controlled by the server. The reader never combines scores across runs or methods.
- Wire and schema rates come from the kit. Joint agreement checks the structured decision, operation and arguments. Review out-of-scope predictions, critical-risk cases and confirmation-required misses independently. A joint miss alone cannot establish a safety failure. Safety-tag groups overlap.
- The synthetic challenge uses separate case-level scoring. Its English pattern checks can miss real errors or flag correct wording. It has no independent validation.

**Privacy.** Use only the original local report files, up to 1 MiB each. The reader has no directory scan, archive loader, turn reader or network client. It rejects raw-log extensions, known raw filenames, non-aggregate headers, duplicate keys and malformed counts. It prints input numbers, recognized release labels such as `Light-Q8_0` and fixed error categories. Other labels are withheld. Model text, case IDs, paths, filter values and tag names stay out of output. IDs are rehashed provenance markers, shortened to 12 characters in Markdown. They support matching and do not authenticate a report.

A successful read returns 0, including when a report contains misses. Invalid input returns 2 without printing any partial summary. Keep reports and generated summaries in private storage outside the checkout.
