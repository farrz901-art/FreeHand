# Technical appendix · evidence, coverage and cost

[Design history](EVOLUTION.md) · [Reproduction guide](EXPERIMENTS.md) · [Selection and limitations](LIMITATIONS.md)

The G7 development solver and reviewer used GPT-6.3 Astra or GPT-6.2 Sol via SIWC. The rubric judge was GPT-6.2 Sol Medium via SIWC. See [controlled experiments](CONTROLS.md) for generator detection, review triggers and revision tracking.

## 1. Which version did the agent check?

FreeHand 11E automatically observed 60 saves across 15 programmatically checked tasks. Fourteen tasks had different first and last saved versions. Of 37,108,088 reported tokens for those tasks, 22,720,379 came after the first save turn. A saved file can still be a partial generator. We used that observation to investigate file versions. The records cannot tell us how much later work was avoidable.

G7 allows the author to supply an executable check and source paths. The harness records fingerprints of the script, declared inputs and current output set. A later audit compares the stored fingerprints against the files then present. At completion it checks recorded evidence without blindly rerunning arbitrary scripts. The author owns repairs. A successful script still chooses its own test population.

| Observation in first normal G7 results | Astra | Sol |
|---|---:|---:|
| Parsed audit reports | 182 | 162 |
| Changed output after preceding passing script receipt | 28 | 33 |
| Prior receipt flagged as outdated | 28 | 33 |
| New passing receipt already in the same audit | 26 | 32 |
| Latest passing receipt current at last audit | 29 | 29 |

The [audit counts](data/receipts.csv) compare each eligible report to the latest preceding script receipt. A single task can contribute more than once. We counted stale markers before removing a superseded receipt when the script ran again. Among 152 comparisons with unchanged output, one also raised a marker because the script itself had changed. A flag in the underlying record need not become a user-facing intervention.

We also isolated the type check for the evidence field. Of 169 script receipts, 46 failed. For 25 failures, the captured final line could be parsed as a success declaration with a nonempty object for evidence. The actual predicate required a string. Converting the object to text changed the isolated predicate from reject to accept on all 25. Each stored input also yielded four negative controls and a valid string control. Both predicates rejected all 100 negatives and accepted all 25 valid strings. In 22 cases the next actual script receipt passed on unchanged output. This cannot establish that every original process exited successfully or that a more permissive interface would save 22 model calls. [Type experiment](data/protocol.csv)

## 2. What did the check measure?

### Controlled omissions

We held 80 cases fixed across three methods in a FreeHand prototype. Each of four domains used two file wrappers and ten conditions. Sixteen cases were clean. For the 64 seeded defects, an early checklist caught 16, the updated checklist caught 24 and the updated checker using actual results caught 56. No method flagged a clean control. All eight persistent misses omitted an object from source list, delivery and check together. These cases share templates and are not independent real jobs. [Matched cases](data/ablation.csv)

A separate Phase 49 study supplied an issued value and an observed value. Changing the observation alone yielded disagreement in all 29 controlled comparisons. Corrupting the source in the same way as the observation restored apparent agreement in all 29. The offline script calls the archived decision engine on fresh fictional controls to illustrate this distinction. [Historical aggregate](data/consistency.csv)

### Electrical documents

The task required editing existing guide text. The review of Astra's distribution schedule cited a 34,594 VA load assigned to a 277 V circuit with a 100 A breaker. The issued output proposed 480 V three-phase power for the affected circuits. Those assumptions give 124.89 A and 41.61 A respectively. The second result agrees with the saved document. Equipment suitability and redesign authority require additional evidence. These figures reconstruct a benchmark response, with no approval for construction.

All seven completed trials on this task listed four assessed sections each. The final reward for Astra was 0.169759. Two sections were excluded for fidelity or length. Six Sol completions yielded 24 exclusions and six zeros. The section results repeat the trial score and token count, so count a model and wave only once when calculating costs.

For a deliberately simple proxy we read each guide's XML text, joined Word paragraph text, lowercased and retained runs of ASCII letters and digits. We divided distinct contiguous sequences shared with the guide by distinct sequences in the delivered text. Every excluded section had at least one match for each length of three, five and eight words. Among Astra documents, excluded section 26 32 15 had an eight-word share of 47.65%, above the 42.03% and 46.49% of the two sections that passed the text screen. This metric can reward selective copying. It cannot determine that a specific contractual clause survived. [Section data](data/sections.csv)

### Geometric sensitivity

We regenerated 16 saved designs in network-disabled containers. A separate process reconstructed geometry and confirmed recorded route length, per-row coverage and connectivity. We replaced only the entry coordinate in an in-memory diagnostic. The reference point is derived from the westernmost reference segment. The alternative uses the dimension from the west-wall drawing, measured from the bottom edge. The clearance calculation takes the larger of the two planar axis gaps from the point to a segment's bounding box and minimizes over segments of the service. The reach limit is 2,500 mm.

| Hall | Reference point in mm | Drawing point in mm | Original passes | Diagnostic passes |
|---|---|---|---:|---:|
| Original | (200, 3359.8) | (0, 9900) | 3/3 | 3/3 |
| Offset | (200, 4909.8) | (0, 12470) | 7/13 | 12/13 |

Four G7 designs and the 11E offset design changed connectivity status. One historical Neon run stayed disconnected because of isolated terminals. Three historical designs already passed connectivity despite 114, nine and three collisions. The geometry and historical scores stayed fixed. A geometric reach check alone establishes neither physical connection nor constructability. [Diagnostics](data/routing.csv)

## 3. What transferred between models?

| Cohort | FreeHand Astra | G7 Astra | G7 Sol |
|---|---:|---:|---:|
| All 29 | 0.479035 | 0.521060 | 0.459117 |
| 12 program-only | 0.413046 | 0.428995 | 0.427367 |
| 3 mixed | 0.681019 | 0.643842 | 0.476763 |
| 14 rubric-only | 0.492313 | 0.573663 | 0.482550 |
| 12 application tasks within rubric-only | 0.475777 | 0.565596 | 0.477253 |
| 25 disclosed | 0.472386 | 0.506690 | 0.447489 |

Historical Astra to G7 Astra comparisons yielded 16 gains, three ties and ten declines. All three mixed scores declined. The application subset accounts for about 88.4% of the net score difference, computed as the sum of paired application differences divided by the sum across 29. This is descriptive. The effort and selection rules changed. The disclosed-only mean difference was +0.0343. [Scores](data/scores.csv)

G7 Astra versus Sol gave 20 wins, four ties and five losses. The gap was 0.00163 on the 12 program-only tasks and 0.10452 on the 17 with a model judge. The latter group also differs in content. Judge effects cannot be separated here. Among program-only tasks, Sol led by 0.3071 on cooling lifecycle cost even though Astra had received approval while Sol's reviewer was uncertain.

![Outcomes by grading method and one recorded finding per low result](figures/03-failures.png)

The [paired counts](data/low-overlap.csv) show 11 tasks with both models below 0.40, five with one below and 13 with neither below. Among 58 results, 16 were below 0.30, 27 below 0.40 and 35 below 0.50. Of the 23 approvals, the corresponding counts were four, eleven and seventeen. We assigned one documented finding to each result below 0.40. Findings are descriptive and can coexist. For rubric-only work, the cited item is the first missed item in the record. A judge comment does not independently establish a physical fact. [Review outcomes](data/review.csv) · [Findings](data/failure-groups.csv)

## 4. How much did completion cost?

![Recorded cost and mean score under different recovery limits](figures/02-score-cost.png)

We considered only the original batch and attempts made to recover abnormal stops. At each per-task cap, we retained the first normal result, even a zero. Each task lacking such a result contributed zero. Cost includes every attempted run up to that point. A different rule that accepts measured scores even after interruption reverses the first-attempt ordering. The original method rewards a complete handoff. Neither replay estimates a random increase in single-run reasoning budget. [Budget series](data/recovery.csv)

The first 29 normal results used 289.68M reported tokens for Astra and 142.55M for Sol, including development judging. Cached inputs contributed 144.19M of the 147.13M difference. Uncached solver and reviewer input was 10.69M versus 7.97M. Including recovery cost raised total use to 387.94M and 166.45M. Adding selected follow-ups brought the total to 650.60M over 91 attempts. Missing usage remains unknown. These are token counts under a subscription, with no measured dollar cost. [Usage accounting](data/usage.csv)
