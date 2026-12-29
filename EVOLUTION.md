# How FreeHand informed G7

[Archive overview](README.md) · [Methods](RESEARCH.md) · [Data and code](EXPERIMENTS.md)

The phase labels are research checkpoints. The short hashes identify original revisions in local development histories. Only 11E and 49 are archived here as complete source snapshots. G7 is a separate implementation. The 91 G7 attempts exclude the FreeHand trials.

## One shell and a recoverable draft

**11E · c109b22.** We adapted the Microsoft FreeHand runtime to the PLE task bridge. The model used Bash to run engineering code, discover optional helpers, query connected applications and manage context. The host could observe a saved candidate even before the author requested completion. The [prompt](phase11e/competition_prompt.md), [context interface](phase11e/context_view.py) and [delivery code](phase11e/delivery.py) show the separation.

We counted [10 explicit inspections and zero explicit edits](data/early-observations.csv) of context over 29 selected results. That is an adoption measurement. It tells us little about implicit context handling. Automatic saves were more revealing. Among 15 tasks with saved outputs, 14 changed between the first and last saved version. The author could spend much of a run working on a draft after it already existed. This led us to ask which version a check covered.

## Optional checks and the danger of a small pilot

**C5-A and C5-AB · 2384aab, 141c3dd, c2192a7.** We added guidance on consequential assumptions, followed by optional table and document checks and a prompt describing how to discover them. Nine attempts supplied six verified task results. The mean gain of 0.0213 became a loss of 0.0179 when we left out the engineering estimate task. Four of six scores fell. Several features changed together and retries were uneven. [Pilot aggregates](data/pilot.csv) preserve this failed generalization test.

**Phases 16–19.** We investigated delivery recovery and separate review. An interrupted session could still leave a gradeable file. A researcher could also make a correction after seeing a failure. Our subsequent analysis kept the original solve, the recovered handoff and any researcher intervention separate. We do not report an effect size for these incomplete pairs.

## What is a connected system?

**Phase 32 · 27a81ee.** In an earlier Gemini 4 Neon Standard run, an offset data hall had no hard clashes. The model checked five main segments each for the cable tray and power busway. The evaluator also counted eight terminal objects per system. The largest connected group contained only five of thirteen segments. Each system had nine components. Our [later diagnostic](data/routing.csv) found that changing the entry coordinate did not fix this historical failure. Tracking a single continuous trunk would miss the disconnected terminals.

## Separating author, checker and reviewer

**Phases 35–37 · 6b2e811, e523b80, b898bb8.** We separated the author's engineering choices, executable verification and review in a fresh conversation. Investigation moved toward comparing the issued source list, the exported object set and the actual checker result. In [80 controlled cases](data/ablation.csv), reading the checker result exposed every seeded defect except an omission shared by all three inputs.

**Phases 38–42 · 1ef6d8b, 1eb6179, caa864d.** We added more readers, full-page text search, visual crops, object comparisons and evidence linked to revisions. A [known-position OCR test](data/ocr.csv) moved from 11 to 38 correct reads out of 41. A human had already selected each target. The agent still had to choose the right sheet, revision and location on its own. The [reader provenance](phase49/ORIGINS.md) identifies the block adapted from Suderman's implementation.

**Phases 47–49 · f331839, c419537.** We tracked revisions, authority, effective dates and application readback. The later tree includes [source applicability](phase49/authority.py), [revision evidence](phase49/assurance.py), [review investigation](phase49/investigator.py) and an [application ledger](phase49/state_evidence.py). A deliberate [shared-error experiment](data/consistency.csv) passed all 29 comparisons after both inputs received the same wrong value.

The GPT research sibling at 3289826 started two real trials. Both ended abnormally before independent review. In the offset attempt, [92 of 123 operations](data/image-operations.csv) attached or recalled images. The starter template remained unchanged at interruption. This shows the exposure created by delaying a draft. It does not establish what the model would have done with more time. The Phase 49 source snapshot preserves the separate Google candidate.

## The new codebase

**Native revisions · 8dc6cb9, 93af595, 0319c53, c3c8d09.** We began a separate implementation on the [Google Research custom-openai sample](https://github.com/google-research/ple/tree/40357c967e22240509792623c54ffd4a61e044d3/sample_submissions/custom-openai). We replaced the single-shell interface with explicit file, drawing, audit and completion tools alongside Bash and applications. A reviewer could run calculations in a new conversation. A sliding image policy repeatedly changed earlier messages. On the same sequence of 49 small images, batch eviction changed history three times versus 33 for sliding eviction. The [sequence results](data/eviction.csv) measure history changes, with no conversion to provider charges.

**R2 integration · 9ae28ce through 5d50897.** Our native mainline incorporated substantial Apache-2.0 code from [Omar Mohamed's Veritas PLE v2.5](https://github.com/omar7550/veritas-ple/tree/49e54970f36126b6e6391a114947218da64dd4b3) via a local R2 fork at ab2a344. The reused modules include prompts, tool schemas, the author and peer loops, image budgets, context management, application discovery and completion logic. We retained local engineering probes and version checks and restored batch-result handling and Word and CSV checks. No upstream competition output was used as a submission.

**G1–G6 · 1aeb062, df18a7b.** The local changes cover generator and file discovery, focused decision review, checks bound to declared sources and saved output, application identity and readback, controlled counterexamples and recovery when a long summary fails. The task bridge, in-harness image processing and external development transport serve different purposes. The competition branch uses the evaluator's model endpoint. Personal subscription adapters remain outside it.

**G7 · evaluation of df18a7b.** We ran GPT-6.3 Astra and GPT-6.2 Sol through SIWC on the full development set, with GPT-6.2 Sol Medium via SIWC for rubric grading. [Offline controls](CONTROLS.md) test the engineering mechanisms separately. The paired archive uses first normal completions. The competition export uses 25 Astra results with one disclosed routing substitution. See the [technical appendix](RESEARCH.md) for improvements, regressions and scoring conditions.

The lesson that survived the rewrite was to ask what changed, which evidence depended on it and whether the decisive requirement was ever represented. For the submitted implementation, consult [farrz-ple at the selected revision](https://github.com/farrz901-art/farrz-ple/tree/b3e262b15063276792fa9aa1c841ee70169dba6a).
