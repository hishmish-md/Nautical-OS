# Private learning review

Use the existing paired reports to plan a fresh development review. From the repository root with Python 3.11 or newer, choose a new Markdown file outside the checkout. The tool uses the standard library and the existing [serving](../../qa/serving/README.md) and [aggregate](../reports/README.md) validators.

```sh
python -IB training/review/priorities.py --reports ../Serving-01 --output ../review.md
python -IB training/review/test_priorities.py -v
```

Omit `--output` to print the queue. The only report inputs are these four files in the selected directory.

| Producer | Light | Full |
| --- | --- | --- |
| [HTTP evaluator](../HTTP_EVALUATION.md), complete original-menu test aggregates from `--output` | `light-bnb4-test.json` | `full-bnb4-test.json` |
| [Synthetic challenge](../challenge/README.md), complete `--json` aggregates | `light-challenge.json` | `full-challenge.json` |

No model, private dataset, turn log, timing file or GPU is needed. The abbreviated HTTP console report and UI summary omit required breakdowns. Keep full reports private. Each file must be regular, local and at most 1 MiB. Invalid inputs, incompatible selections, incomplete scoring and existing output files return exit code 2.

## Interpret the queue

- Start with scope and safety flags. Remaining rows are ordered by the larger miss count of the two tiers. This prioritizes review volume and can favor larger groups. A small difference is weak evidence.
- Rows show misses over the group size. The separate signals column gives Light and Full counts in that order. Test component counts come from checking rounded rates against whole-turn counts. Scope, decision, operation and argument errors can overlap. Expected decisions describe the required response type. Reports lack enough detail to attribute errors to a particular operation.
- Compare the same report family across tiers. The synthetic challenge has separate scoring and no independent validation. Matching digests check consistency and cannot authenticate a model or its server settings.
- Review one brief against the [public registry](../reference/registry/operations.json) and independently sourced facts before drafting any material. Confirm the gap on fresh development examples. Keep scenario and fictional-tool families together when reserving a new evaluation split.

**Private evaluation only.** The reader performs no inference, training or upload. It emits fixed text and aggregate numbers, omitting report labels, digests, paths and case IDs. Keep the original test and challenge out of prompts, retrieval, training and authoring. Once these findings influence development, reserve an independent evaluation for subsequent claims. See the [dataset card](../cards/DATASET.md) for unresolved permissions.
