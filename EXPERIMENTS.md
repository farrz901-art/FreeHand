# Reproduction guide and data dictionary

[Findings](RESEARCH.md) · [Archive boundaries](LIMITATIONS.md) · [CSV checksums](data/SHA256SUMS)

## Run locally

Use Python 3.11 or newer. Run from the repository root. The first command uses only the standard library, reads local files and makes no model calls.

```sh
python -I -B experiments/reproduce.py
```

It verifies the 22 CSV checksums, matches historical rows to the paired file, recomputes three comparison groups per model, totals the controlled omission cases, checks the geometry and text summaries, and reconciles the recorded recovery endpoints. It then imports the Phase 49 decision engine and readback ledger. Four fictional fields cross five conditions each. Two simulated application lookups distinguish matching and mismatched record IDs. No archived solver or arbitrary generated task script runs.

With Pillow 10 or newer and Segoe UI and Consolas or the DejaVu Sans and Mono fonts available, this optional command overwrites the four rendered PNGs in this archive.

```sh
python -I -B experiments/figures.py
```

The architecture diagram and cover are schematics. The recovery and failure figures read the numerical tables. The labeled observations come from the documented study. Font differences can alter raster output.

## Which results can be checked here?

**Recompute from disclosed rows.** All 25 public task rows, the complete program-only and hybrid subsets, matched synthetic case counts, section statistics and routing diagnostic totals are available. Readers can audit the tabulation, but reproducing the original model calls or generating the IFC files again would require additional material.

**Audit aggregate arithmetic.** Four application tasks are absent from individual records. Full-set means, method groups containing those tasks, counts of review outcomes and trial-level recovery totals cannot be independently regenerated in full from the disclosed rows. The tables retain their original denominators. No synthetic rows have been inserted to fill the gaps.

**Exercise historical code.** The small controls in [reproduce.py](experiments/reproduce.py) use the actual archived Phase 49 modules. They illustrate a mechanism on new fictional records. They do not recreate the original 29 normalized cases. The other experiments below are saved observations and matched diagnostics.

## Data dictionary

CSV files use UTF-8. Model labels astra and sol refer to G7 unless a system or revision column identifies an earlier run. The term normal refers to the first normally concluded result for that task and model. Scores are on a 0–1 scale. Times are in seconds. Reported tokens include cached input once. Missing receipts are not assigned a price.

### Tasks and attempts

| File | Unit and interpretation |
|---|---|
| [historical-results.csv](historical-results.csv) | One of 25 disclosed 11E tasks. Original domain and mode labels, stop status, worker attempts, reported tokens and missing receipts. |
| [paired25](data/paired25.csv) | One disclosed task. Mode checks means program only, checks-judge means hybrid. Application is a subset flag. Effort applies to G7. Tokens exclude judging. Scores retain the first normal routing zero. |
| [scores](data/scores.csv) | One cohort and model. Tokens are totals, not averages. Applications overlap rubric-only. Disclosed is a separate 25-task cut. |
| [usage](data/usage.csv) | One G7 model and scope. Normal includes 29 selected results. Through settlement includes interruptions up to completion. All adds targeted attempts. Input includes cached tokens. The total also includes output and accepted judge usage. |
| [recovery](data/recovery.csv) | Per-model attempt cap, cumulative attempts, normal completions, tokens, unresolved counts and mean over 29. The first measured-or-zero value repeats the fixed first-pass sensitivity comparison. |
| [review](data/review.csv) | Counts and final scores by intermediate decision. The all and both rows overlap the detail rows. |

### Paired and synthetic controls

See [the control guide](CONTROLS.md) for the optional parser replay and study design.

| File | Unit and interpretation |
|---|---|
| [low-overlap](data/low-overlap.csv) | One scoring method across 29 paired first completions. Low means strictly below 0.40. Each task contributes to one of four mutually exclusive columns. |
| [generator-tests](data/generator-tests.csv) | One synthetic instruction and harness revision. Compare both generator and positional replay booleans to their expected labels. |
| [review-selection](data/review-selection.csv) | One set of 56 simulated Word memos per revision, heading and time budget. Plain means case review, explicit means acceptance, native means original topic. |
| [revision-tests](data/revision-tests.csv) | One synthetic case under one of seven modes. The flag counts stale markers, including those after a failed check. Use bound versus omitted to isolate source registration. Blank retry fields mean the observation does not apply. |

### Historical experiments

| File | Unit and interpretation |
|---|---|
| [early-observations](data/early-observations.csv) | 11E aggregates. Changed compares first and last saved fingerprints within each task. Token share uses only the 15 saved tasks. |
| [pilot](data/pilot.csv) | C5-AB changes relative to the early archive. One aggregate for the six selected tasks, one for the same cohort without engineering estimate. |
| [ablation](data/ablation.csv) | One synthetic case per domain, wrapper and change. The three binary outputs indicate whether the method flagged a problem. A flag on clean is a false positive. The n column describes the fixture size. |
| [ocr](data/ocr.csv) | Correct recognition at preselected positions. Legacy used the older size budget, wide the overview, and 1280 and 1568 the requested crop dimensions. The 41 targets include duplicate source content. |
| [consistency](data/consistency.csv) | Phase 49 counts over 29 constructed records per condition. No source can leave all listed counters at zero. Missing evidence is not agreement. |
| [image-operations](data/image-operations.csv) | One interrupted GPT sibling run. File reads count task-side events, not provider image transmissions. |
| [eviction](data/eviction.csv) | One implementation in the same small-image sequence. Positions are one-based additions that caused earlier history to change. |

### Diagnostic records

| File | Unit and interpretation |
|---|---|
| [receipts](data/receipts.csv) | Events count reports or comparisons. Runs count distinct selected results with the event. Changed and same compare the latest preceding passing receipt. Caught counts stale flags, inline counts a new pass in the same audit. Object means a recoverable nonempty evidence object in a rejected success message. |
| [protocol](data/protocol.csv) | Matched type-check tests. Stored is the original object form. Negative, blank, empty and omitted are controls. Text is a valid string control. Only the nonempty evidence object is converted. |
| [sections](data/sections.csv) | One evaluated section. Wave is a run label. Group by model and wave before summing task tokens. Coverage and length ratio come from the verifier. Matches and share are independent phrase diagnostics. Empty reason means the section cleared this text screen only. |
| [routing](data/routing.csv) | One rebuilt design. Sample is a historical tag or G7 wave. Reference and drawing are binary connectivity decisions. Kit and draw gaps are planar axis gaps in millimeters. Historical and G7 rows include different efforts and repeated tasks. |
| [failure-groups](data/failure-groups.csv) | One documented category per result below 0.40, aggregated across both models. |
| [failure-evidence](data/failure-evidence.csv) | The 25 low results on disclosed tasks, one row per model and task. This count coincidentally equals the number of disclosed tasks. Evidence records a selected missed condition, not a complete causal diagnosis. |

## Interpreting the evidence

The archived evaluations used the final Kit reward. A task's internal diagnostic score may use a different rule. Script success indicates that an author-supplied program reported success. It does not certify that a listed source was actually read. Technical details of the [electrical and routing diagnostics](RESEARCH.md) describe the separate post-run comparisons. None of the reference coordinates or post-run grading observations were supplied to the solving agents.
