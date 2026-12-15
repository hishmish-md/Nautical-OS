# Offline Evaluation Independence Audit

This directory contains an offline, standard-library-only audit tool for the locked private Nautical v2.1 kit. It reads the verified archive in memory without extracting files, executing archive code, or writing intermediate data, and emits a Markdown report containing only fixed schema labels and aggregate counts.

## Requirements

- Python 3.11 or newer (standard library only, no third-party packages)
- The unchanged locked private `Nautical-v2.1.zip` archive outside this repository
- An existing private output directory outside this repository for the fresh Markdown report

## Running on the Locked Private Archive

Run from the repository root using isolated mode (`-I`), no site imports (`-S`), and no bytecode files (`-B`).

```bash
python -ISB training/audit/overlap.py \
  --archive ../private-inputs/Nautical-v2.1.zip \
  --output ../private-reports/nautical-v2.1-overlap-audit.md
```

On Windows PowerShell from the repository root

```powershell
python -ISB training/audit/overlap.py `
  --archive ..\private-inputs\Nautical-v2.1.zip `
  --output ..\private-reports\nautical-v2.1-overlap-audit.md
```

The command fails if the output path is inside the repository, if the output file already exists, if the archive or `dataset/raw/revised.jsonl` fails the checked-in `training/source.lock.json` verification, if any record fails `record.schema.json` validation (including duplicate JSON keys, duplicate record IDs, or unexpected labels), or if split conversation or assistant turn counts differ from the locked v2.1 profile (5,500 conversations and 13,984 assistant turns).

## Running the Synthetic Unit Tests

The unit tests use tiny in-memory synthetic rows and require no private archive, network access, or external packages.

```bash
python -ISB -m unittest discover -s training/audit -v
```

## What the Report Measures

- Fixed per-split counts for conversations, assistant turns, message roles, assistant turn decisions, expected final decisions, categories, risk levels, confirmation flags, verification flags, difficulty, and source type
- Grouping coverage counts (distinct scenario families, family size distribution, subcategories, fictional tool families, and counterfactual pairs) and within-split duplication counts
- Directional cross-split exact reuse across `train -> validation`, `train -> test`, `validation -> test`, and `train or validation -> test`, reporting both later rows hit and distinct keys hit with explicit denominators
- Separation of single-user-turn vs multi-user-turn openers and first assistant turn prefixes vs later assistant turn prefixes (excluding system prompts so tool-menu shuffles do not mask identical dialogue prefixes)
- Normalized comparisons (Unicode NFKC, casefold, and whitespace collapsing only) and one diagnostic coarse template comparison masking unambiguous literals (`<IP>`, `<TIMESTAMP>`, `<HEX>`, `<VERSION>`, `<NUM>`)
- Bounded deterministic MinHash LSH near-overlap screening on longer openers (at least 12 normalized tokens, 3-word shingles, exact Jaccard at least 0.75, capped buckets and candidates) without quadratic worst-case work
- Overall and risk-specific duplicate and cross-split overlap tables with low-denominator flags below 20 rows

## Privacy and Method Boundaries

- The report never outputs prompts, answers, snippets, user paths, record IDs, scenario family names, subcategories, arbitrary tool names, private hashes, or per-example rows.
- Exception output on failure is sanitized to fixed messages without file paths or row content.
- Zero surface overlap does not prove semantic split independence, and diagnostic template reuse alone does not prove contamination.
