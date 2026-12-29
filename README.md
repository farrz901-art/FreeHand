# FreeHand for PLE

**Looking for the competition harness?** [Run farrz-ple on one task](https://github.com/farrz901-art/farrz-ple#run-one-task). This repository contains the earlier FreeHand prototypes and the evidence behind our design decisions.

**To reproduce the analysis locally**, use Python 3.11 or newer. The script reads the published tables and runs offline checks without Docker, API keys or model calls.

```bash
git clone https://github.com/farrz901-art/Ple-Freehand-farrz.git
cd Ple-Freehand-farrz
python3 -I -B experiments/reproduce.py
```

How do you tell whether an agent checked the design it actually handed over? We followed that question from a single-shell experiment to [farrz-ple](https://github.com/farrz901-art/farrz-ple), our separate competition implementation. This repository preserves the early code, experiments that changed our approach and results that got worse.

[Design history](EVOLUTION.md) · [Engineering cases](RESEARCH.md) · [Data dictionary](EXPERIMENTS.md) · [Selection and privacy](LIMITATIONS.md)

## What changed across 29 tasks?

| Public development cohort | Mean | Below 0.40 | Reported tokens per task¹ |
|---|---:|---:|---:|
| FreeHand 11E · GPT-6.3 Astra | 0.479035 | 16 | 2.07M |
| farrz-ple G7 · GPT-6.3 Astra | **0.521060** | **13** | 9.97M |
| farrz-ple G7 · GPT-6.2 Sol | 0.459117 | 14 | 4.90M |

¹ Selected runs, including cached input and excluding judging. All GPT development runs used **SIWC** personal subscription access. GPT-6.2 Sol Medium via SIWC judged the rubric portions. The G7 reviewer used the solver model in a separate conversation. The competition target is Gemini 4 Neon.

The early archive includes four abnormal stops. G7 retains first normal completions, including zero scores. Effort, Kit version and recovery policy changed. Of Astra’s 29 paired scores, 16 rose, three tied and ten fell. All three tasks that combined a program and a judge declined. [Full aggregates](data/scores.csv) · [25 disclosed pairs](data/paired25.csv) · [Usage](data/usage.csv)

![Astra and Sol both scored below 0.40 on 11 tasks. Paired outcomes and the findings for all 27 low results.](figures/03-failures.png)

## Follow the decisions

| Question | Observation | Where to look |
|---|---|---|
| When does a draft become final? | 14 of 15 automatically saved tasks changed after the first save. | [11E saves](data/early-observations.csv) · [Delivery code](phase11e/delivery.py) |
| Did stronger instructions help? | Two gains and four declines. Omitting one task reversed the mean gain. | [Pilot](data/pilot.csv) |
| What did better checks still miss? | Reading actual results detected 56 of 64 defects. Eight shared omissions escaped. | [80 cases](data/ablation.csv) · [Phase 49](phase49/assurance.py) |
| Did bigger images solve visual search? | Better crops helped at known positions. One interrupted run spent 92 of 123 operations on images. | [OCR](data/ocr.csv) · [Image operations](data/image-operations.csv) |
| Which changes reached G7? | Better generator recognition, optional focused review and checks tied to declared file versions. | [History and credits](EVOLUTION.md#the-new-codebase) · [Controls](CONTROLS.md) |

## Inspect the engineering evidence

**Data hall.** Eight disconnected branches, a clash and an ambiguous entry coordinate can each explain a failed route. We held geometry fixed across 16 designs to separate those failure modes. [Routing records](data/routing.csv)

**Electrical specifications.** A corrected current calculation still left the issued document short of the required guide text. Inspect all 28 assessments from seven completed trials. [Section records](data/sections.csv)

**Revision controls.** In 56 synthetic cases an edited source invalidated a registered check 56 times when declared and zero times when omitted. Test a more basic assumption by checking what happens when the script only tests for nonempty output. [Methods and results](CONTROLS.md)

![The separate farrz-ple system and the path back to the author after a failed check.](figures/01-architecture.png)

## Reproduce the offline analysis

The command at the top of this page verifies 22 CSVs, recomputes the disclosed comparisons, reconciles study controls and exercises parts of the archived Phase 49 logic. To check the current parser against all 14 synthetic prompts, place the competition checkout beside this directory and run the optional command in the [control guide](CONTROLS.md). The [experiment guide](EXPERIMENTS.md) explains how to rebuild the figures.

<details>
<summary><strong>Recovery budget and additional attempts</strong></summary>

![Mean over 29 tasks by retry cap. Extra attempts on completed specifications are shown separately.](figures/02-score-cost.png)

We recorded 91 G7 attempts. Reaching 29 normal results per model required 45 Astra and 33 Sol attempts. The other 13 were targeted follow-ups. Missing usage remains unresolved. [Budget replay](data/recovery.csv) · [Accounting](data/usage.csv)

</details>

## Source snapshots and acknowledgments

| Archive | Original revision | Contents |
|---|---|---|
| [FreeHand 11E](phase11e/) | `c109b2274b5dbd254c3052084792fb64e44d43eb` | Single Bash interface, context controls, automatic saves and task bridge. The endpoint is a placeholder. |
| [FreeHand 49](phase49/) | `c4195372a715a8df14a9c9d3022595c587c0c563` | Source investigation, conditional review, application readback and revision checks. No 29-task score is attributed to this snapshot. |

These hashes identify the original development revisions. This archive has a separate Git history. See [11E origins](phase11e/ORIGINS.md), [49 origins](phase49/ORIGINS.md), [Microsoft FreeHand](phase11e/upstream/FREEHAND-LICENSE), [Google PLE](phase11e/PLE-LICENSE), [AEGIS](phase49/capabilities/SOURCES.md), [Suderman](phase49/SUDERMAN-LICENSE) and [websockets](phase49/WEBSOCKETS-LICENSE).

The G7 competition implementation uses Google Research’s custom-openai sample and substantial code from Omar Mohamed’s [Veritas PLE v2.5](https://github.com/omar7550/veritas-ple/tree/49e54970f36126b6e6391a114947218da64dd4b3). See the [selected submission revision](https://github.com/farrz901-art/farrz-ple/tree/174b4ce42b91d7227e9a0f3cf7af9da20a74eb46) for the executable, attribution and Kit commands.

## Why 25 individual rows?

Four application exports contained private-key markers in database snapshots. We excluded their individual records from both repositories. Only aggregate statistics include them. Public tables can reproduce the disclosed 25-task subset. The 29-task aggregates require the withheld observations. The archive contains no original task packages, raw trajectories or subscription configuration.

The competition export also uses one later successful routing attempt. With four missing tasks counted as zero its local mean is **0.469755 over 29**. [Compare all three selection rules](LIMITATIONS.md)

## What we left for future work

Time and funding limited how far we could take this research. The competition harness chooses a reasoning level at the start of each task. We did not get to test whether an agent could adjust that level as it works, using the quality of the current design, the risk of violating a constraint and the likely benefit of another round of computation. We also left other approaches to physics-based reasoning for future work.
