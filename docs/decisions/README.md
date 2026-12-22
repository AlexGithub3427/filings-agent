# Decision log

One file per feature category. Each file records what has been built, and the design decisions behind it: what was chosen, why, what was rejected, and when to revisit it. Decisions that change system behavior cite the eval numbers that justified them.

| Category | File | Built so far |
| --- | --- | --- |
| Ingestion | [ingestion.md](ingestion.md) | ING-1, ING-2, ING-3, ING-4, ING-6 |
| Retrieval | [retrieval.md](retrieval.md) | BM25 stage (with AGT-1), RET-1 |
| Agents | [agents.md](agents.md) | AGT-1, AGT-2 |
| Evaluation | [evaluation.md](evaluation.md) | EVL-1 to EVL-4, dev set v1 (in review) |
| Observability and reliability | [observability.md](observability.md) | OBS-1, OBS-2 |
| Demo | [demo.md](demo.md) | none |
| Write-up | [writeup.md](writeup.md) | none |

## Entry format

```markdown
### D-<AREA>-<n> · <short title>
_<date> · <feature ID(s)> · status: accepted | superseded by D-… | revisit_

**Decision:** what was chosen.
**Why:** the reason, with eval numbers when behavior changed.
**Rejected:** alternatives and why not.
**Revisit when:** the condition that would reopen it.
```

Never edit an accepted decision's substance. Write a new one that supersedes it.
