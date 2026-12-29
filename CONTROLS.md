# How much did the new engineering checks change?

[Archive](README.md) · [Data dictionary](EXPERIMENTS.md) · [Live development findings](RESEARCH.md)

We studied three decisions in isolation. Can the harness recognize a generator? Does the wording of a memo change who reviews it? When should evidence expire? All three tests used synthetic inputs, with no paid calls. The 56 simulated cases reuse 17 simplified rules. They have no connection to the contents or scores of the hidden evaluation.

## 1. Recognizing a generator

A task may ask the agent to submit a program that writes an IFC building model to a file named on the command line. A referenced program could also be a tool the author should only read. We wrote 14 instructions with paired expectations for generator detection and eligibility for replay with an output path. A case counts as correct only if both decisions match.

| Revision | What ran | Correct |
|---|---|---:|
| R · `ab2a344` | Local Veritas R2 research fork | 5/14 |
| B · `5d50897` | Integrated baseline | 5/14 |
| G · `df18a7b` | G7 development implementation | 10/14 |

The G7 parser missed three requests involving the path first, passive wording or quoted filenames. One false positive confused an unrelated converter with the deliverable. This test measures classification. It executes no generated program and cannot establish a gain in routing quality. [All 42 observations](data/generator-tests.csv)

To test G directly, check out the [competition revision](https://github.com/farrz901-art/farrz-ple/tree/174b4ce42b91d7227e9a0f3cf7af9da20a74eb46) as a sibling directory and run the following from the archive root.

```sh
python -I -B experiments/reproduce.py --entry ../farrz-ple
```

The optional step checks the SHA-256 of `brief.py` before loading it. The ordinary offline command recomputes the comparison from the stored rows. R and B are recorded baselines, not additional source snapshots in this archive.

## 2. Changing the heading without changing the decision

For 56 intentionally wrong Word memos, the test kept the engineering condition and proposed decision fixed. It varied the topic in the heading. The author was at turn 12 with 1,800 seconds left. Model responses were simulated. The table counts how often the harness requested review.

| Heading | R | B | G |
|---|---:|---:|---:|
| Case review | 0 | 0 | 1 |
| Original topic | 0 | 0 | 24 |
| Acceptance | 0 | 0 | 56 |

All G reviews here were focused. With the original topics and 560 seconds remaining G still requested 24. Counting a review request as a discovered defect would overstate performance. The test establishes sensitivity to wording. [Recorded routing counts](data/review-selection.csv)

## 3. Revising a source

Imagine a system that can supply 180 L/s. A revision changes the demand from 170 to 185 L/s. A memo still says the design meets the requirement. Updating a spreadsheet to agree with the memo can remove a discrepancy and leave both files wrong.

We provided check scripts to G and exercised each synthetic case under seven conditions. The [392 records](data/revision-tests.csv) contain case labels and state transitions. Each condition has 56 cases.

| Mode | Manipulation | Observed in all 56 |
|---|---|---|
| current | Recompute from current source against wrong output | Check failed |
| legal | Reorder equivalent content | Check passed |
| source_missing | Remove current data | Check did not pass |
| fix | Correct the issue and run again | Initial failure, then pass |
| bound | Register the governing source, then change it | Previous evidence flagged |
| omitted | Read that source but register an older file, then change the governing one | No stale flag |
| incomplete | Replace the check with a nonempty test | Wrong output accepted |

In the bound cases, repeating the finish request without a repair ended with unverified status. The mechanism warns about declared dependencies. It cannot discover every dependency the author omitted. These supplied checks do not measure how well a model would write them.

## 4. Paired outcomes in actual SIWC runs

The [overlap table](data/low-overlap.csv) counts each public development task once. At the exploratory threshold of 0.40 we observed 11 tasks below the threshold for both models, two for Astra alone, three for Sol alone and 13 for neither. The 11 shared tasks therefore account for 22 of 27 low results. The four withheld tasks contribute only to aggregates.

The two Astra-only lows were water flushing and heat-rejection lifecycle cost. The three Sol-only lows were settlement verification, mesh resolution and shoring verification. The models differed even though they shared a harness. [Disclosed task pairs](data/paired25.csv)
