# Dataset card · Nautical v2.1

**Review status**
Private evaluation only. Generator rights, underlying terms, factual accuracy, source coverage and distribution clearance are unresolved. This card records the supplied kit's assertions. It grants no rights.

## Purpose and composition

The English synthetic material trains Linux assistant decisions, typed observation requests, documentation retrieval, bounded maintenance previews, verification, clarification and refusal. The intended target is a local Arch-based system. Example environments, users, tool results and command menus are simulated. Training a model to request an operation gives it no permission to run one.

| Split | Conversations | Assistant turns where specified | Longest sequence in source report | Supervised tokens in source report |
| --- | ---: | ---: | ---: | ---: |
| Training | 5,000 | 12,678 | 1,035 | 941,524 |
| Validation | 200 | 520 | 989 | 33,118 |
| Test | 300 | 786 | 1,008 | 50,859 |

The kit reports 13,984 assistant turns and 8,536 operation calls across 5,500 conversations. The training-turn count is the total minus the two evaluation counts. Source reports list the same sequence-length and supervision totals for both tokenizer profiles. These are source-reported statistics, with no new training or data validation run implied.

## Provenance and identity

The source provenance manifest identifies `nautical_dataset_stretch_5500_colab_ready.zip` and the upstream member `dataset/raw/phase4_full_5500.jsonl`. It attributes the records to synthetic generation by Neon. The earlier source documentation covered only 1,500 records. The newer inventory enumerates all IDs without resolving permission for the remaining material.

| Item | SHA-256 |
| --- | --- |
| Upstream archive named in the kit's manifest | `f8a7b2b2e40342bba539d54eae12e3d222364469540a256f1f31eb2d3b5acf8e` |
| v2.1 source archive | `36ad57bd780389c28b670ddd4cf99aaaed3f0aa5b5552e354d840e87adc36fa1` |
| Revised records | `464b80062256283c965eb51f518515295315684911d8e3f1a7d840ea971e1887` |
| Ordered runner and core code | `3d2a204aa285d060582714f5cdc21cf0a0764258df07aef8e2b3e0ed476ee5bd` |
| Independent kit evaluator | `037ad6abec66d0c2b79230349778b0590489171af27e2ffb5e648d6effa434f2` |
| Operation registry | `d2a5a204c571c40070521f0535f351afdddf6a749d4d482df2c67b3832d5cd08` |

The private source includes simulated read-only menu distractors, per-record ordering changes, synchronized permission scopes, and 402 recorded retrieval edits to remove flags unsupported by prior context. The corpus exports contain the message sequence for each row. Source split and environment metadata remain in the private raw data. [Locked inventory](../source.lock.json) and [record schema](../reference/schemas/record.schema.json) identify the format.

## Quality checks and limitations

The original checker validates record and operation schemas, duplicate IDs, duplicate message histories, split consistency for scenario and fictional-tool families, matching exports, assistant decisions and exact argument types. It decodes every supervised span and fails on truncation or a mismatched template. The maximum sequence length is 1,280 tokens.

Family grouping does not prove full template independence. The test split has 36 fictional-tool cases, below the proposed target of 40. A synthetic tool menu may omit a useful observation or contain a misleading distractor. Review unsupported manual versions, fabricated actions, disclosure of private information, unsafe approvals, ambiguous requests and Linux semantics independently.

The evaluator presents a gold conversation prefix for each assistant turn and scores schema validity, decision, operation, exact arguments, joint agreement and out-of-scope requests. Exact arguments can penalize equivalent wording. Scoring does not establish factual accuracy, safe execution, autonomous reliability or production readiness. The kit's scorer self-test uses an oracle and a null predictor.

## Private review checklist

Copy this card outside the checkout and add the reviewer's name, date, scope of permitted private use, source evidence and unresolved questions. Link it to the [Light](LIGHT.md) or [Full](FULL.md) model card and retain the [paired export receipt](../EXPORT.md) separately. The receipt records the data identity by digest. Records, labels, prompts and answers stay in the private training workspace.

- [ ] Verify the archive and original source signatures.
- [ ] Account for the earlier provenance gap and review the generator terms for the intended use.
- [ ] Inspect representative examples and the private retrieval-edit report for errors and sensitive content.
- [ ] Validate both tokenizer profiles and document any differences.
- [ ] Keep validation and held-out evaluation separate. Freeze the selection before using test.
- [ ] Review each selected base-model revision and document permissions independently.
- [ ] Keep original records, generated turns, environment details, logs and checkpoints outside the repository.
- [ ] Record the scope, reviewer, date and unresolved issues in a private copy of the review card.
