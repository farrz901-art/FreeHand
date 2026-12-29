# FreeHand for PLE · research archive

**Which version did the agent check, and what did that check actually cover?** We followed those questions from a single-shell harness to the separate [farrz-ple competition entry](https://github.com/farrz901-art/farrz-ple). This archive preserves two FreeHand source snapshots, sanitized measurements and offline experiments. The G7 competition code and its selected outputs belong to the other repository.

[Design history](EVOLUTION.md) · [Technical appendix](RESEARCH.md) · [Experiments and data dictionary](EXPERIMENTS.md) · [Limitations](LIMITATIONS.md)

![Architecture and design lineage of the G7 entry](figures/01-architecture.png)

## What the records show

| Development sample | Tasks | Mean | Reported tokens per selected result, excluding judge |
|---|---:|---:|---:|
| FreeHand 11E · GPT-6.3 Astra | 29 | 0.479035 | 2.07M |
| G7 · GPT-6.3 Astra | 29 | 0.521060 | 9.97M |
| G7 · GPT-6.2 Sol | 29 | 0.459117 | 4.90M |

The same public task manifest links these snapshots. The early archive includes four abnormal stops. G7 keeps each model's first normal completion, including zeros. Effort settings, Kit revisions, infrastructure and retry selection changed. The historical differences cannot establish the effect of any single feature.

- [25 disclosed tasks](data/paired25.csv) give means of 0.472386, 0.506690 and 0.447489 respectively. [Historical rows](historical-results.csv) retain the original baseline labels and stop states.
- [Aggregate scores](data/scores.csv) include the full 29-task analysis. [Usage](data/usage.csv) separates selected attempts, recovery and all attempts.
- [The electrical case](data/sections.csv) shows why a document can contain many exact guide phrases and still miss the required scope.
- [Sixteen routing designs](data/routing.csv) separate actual collisions, disconnected terminal objects and sensitivity to an inferred service entry. Historical scores remain unchanged.

## Reproduce the public checks

From this directory, with Python 3.11 or newer, run

```sh
python -I -B experiments/reproduce.py
```

The standard-library script verifies data hashes, recomputes the disclosed subsets and runs small synthetic cases against the archived Phase 49 decision and application code. It uses no network, credentials, task containers or models. The [experiment guide](EXPERIMENTS.md) distinguishes these checks from aggregate-only observations and the original offline replays.

## Source snapshots and credits

| Snapshot | Original source revision | Scope |
|---|---|---|
| [Phase 11E](phase11e/) | `c109b2274b5dbd254c3052084792fb64e44d43eb` | Early single-shell harness, automatic saves and task bridge. Local endpoint is a placeholder. |
| [Phase 49](phase49/) | `c4195372a715a8df14a9c9d3022595c587c0c563` | Late research harness with original-source investigation, bounded review, revision checks and application state. No 29-task score is attributed to this snapshot. |

Original commit IDs identify source snapshots. The archive has its own history. See [11E origins](phase11e/ORIGINS.md), [49 origins](phase49/ORIGINS.md), [Microsoft FreeHand](phase11e/upstream/FREEHAND-LICENSE), [Google PLE](phase11e/PLE-LICENSE), [AEGIS](phase49/capabilities/SOURCES.md), [Suderman](phase49/SUDERMAN-LICENSE) and [websockets](phase49/WEBSOCKETS-LICENSE). Each snapshot retains its license and notices. The separate G7 implementation uses Google Research's custom-openai example and incorporates substantial Veritas code by Omar Mohamed. [Provenance and boundaries](EVOLUTION.md#the-new-codebase) explain the transition.

## Disclosure policy

The Kit exported application database state containing private-key markers for four tasks. We withheld all four tasks in full, including their individual rows, names, messages, files and trajectories. Only aggregate statistics include them. This archive contains no original task packages, raw run logs, database snapshots, personal model credentials or production gateway. The different denominators are intentional. See [selection rules](LIMITATIONS.md).
