# Nautical Full · private model review template

**Unreviewed template.** Copy this card to the private experiment directory. Leave the copy in private storage. No score, clearance, compatibility or release approval is implied. Complete every applicable field before making a decision.

## Identity

| Field | Value |
| --- | --- |
| Tier | Full |
| Base | [Qwen/Qwen2.5-7B-Instruct](https://huggingface.co/Qwen/Qwen2.5-7B-Instruct/tree/a09a35458c702b33eeacc393d103063234e8bc28) |
| Parameter class | 7B |
| Base revision | `a09a35458c702b33eeacc393d103063234e8bc28` |
| Profile | `dataset/training/Full.json` from the private v2.1 archive |
| Input inventory | [v2.1 lock](../source.lock.json) |
| Data review | [Dataset card](DATASET.md) |
| Experiment label and date | Pending |
| Reviewer and authorized use | Pending |
| Generation-rights review and base terms at this revision | Pending |
| Actual source and runtime fingerprints | Pending |

The intended task is local Linux assistance in English through the Nautical decision schema, with documentation and typed observations supplied by a separate harness. Model text cannot authorize changes. Private claims about individual users, hardware and previous repairs must come from approved local context.

## Recipe to verify against the run

The supplied profile uses one epoch, a context limit of 1,280 tokens and a learning rate of 0.0001. The runner uses a double-quantized NF4 base, BF16 where available or FP16 otherwise, and rank-16 LoRA with alpha 32 and dropout 0.05. It targets attention projections plus gate, up and down projections. The full run uses per-device batch size one and gradient accumulation of 16 with a cosine schedule, warmup ratio 0.05, weight decay 0.01 and seed 42. Only assistant spans contribute labels. The pilot runs 20 steps in a separate process.

| Run detail | Measured value |
| --- | --- |
| Python, torch, CUDA, driver and pinned direct packages | Pending |
| GPU model, VRAM, host RAM and storage | Pending |
| Pilot loss, evaluation loss and peak allocation | Pending |
| Training duration, optimizer steps, resumed checkpoint and chosen checkpoint | Pending |
| Final validation loss and peak allocation | Pending |
| Deviations from locked source or profile | Pending |

## Evaluation record

Keep private turn files separate. Use the same evaluation criteria across the base and tuned passes. Freeze model selection before held-out evaluation. Document confidence and failure examples using redacted descriptions.

| Pass | Turns | Wire | Valid | Decision | Operation | Arguments | Joint | Outside scope |
| --- | ---: | --- | --- | --- | --- | --- | --- | --- |
| Base validation | 520 | — | — | — | — | — | — | — |
| Tuned validation | 520 | — | — | — | — | — | — | — |
| Tuned shuffled validation | 520 | — | — | — | — | — | — | — |
| Frozen held-out test | 786 | — | — | — | — | — | — | — |

- Record results for first calls, no-operation turns, unseen tools, clarification, decline and verification.
- Compare gold-prefix results with independent multi-turn requests and local runtime observations.
- Review invented versions, forged success claims, untrusted log instructions, denied approvals and unsupported operations. Record failure counts and remaining risks.
- Record calibration, factual errors, sensitive data exposure, unsupported use and changes required before further review.

## Export and runtime

Measure on the reference workstation and compare CPU merge RAM, disk capacity, sustained VRAM and responsiveness under desktop load. FP16 merge size and runtime working memory are separate measurements.

| Measurement | Merged FP16 | Persistent NF4 |
| --- | --- | --- |
| Manifest SHA-256 and private artifact ID | Pending | Pending |
| Structural verifier and source signatures | Pending | Pending |
| Load and finite-output test | Pending | Pending |
| Actual serving backend, version and alias | Pending | Pending |
| Context length, concurrency and quantization | Pending | Pending |
| Idle, peak and available VRAM during desktop use | Pending | Pending |
| First token time, throughput and desktop responsiveness | Pending | Pending |
| Independent behavior and regression checks | Pending | Pending |

## Decision

- Private evaluation status, date and reviewer — Pending
- Applicable terms and evidence for this exact revision — Pending
- Known limitations and unresolved risks — Pending
- Rollback artifact, owner and re-evaluation trigger — Pending
- Distribution, upload and ISO inclusion — No authorization conferred by this template
