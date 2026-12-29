# Selection, privacy and limits

[Overview](README.md) · [Data dictionary](EXPERIMENTS.md)

## Three different questions

| Question | Which results count? | Mean over 29 |
|---|---|---:|
| What was in the early archive? | One selected FreeHand 11E result per task, including four abnormal stops | 0.479035 |
| How did the final system perform in development? | First normal G7 completion for each task with any triggered review completed and Kit score confirmed. Keep zeros. | Astra 0.521060, Sol 0.459117 |
| What is in the competition export? | 25 Astra exports, using a disclosed later offset result of 0.955621 and treating four omitted folders as zero | 0.469755 locally |

The 25 disclosed first normal results average 0.506690 for Astra and 0.447489 for Sol. The historical archive's 25 disclosed results average 0.472386. Do not compare a score with a denominator of 25 to a zero-filled score with a denominator of 29. Organizers can rescore the submitted exports. None of these values estimates hidden-set performance.

## Comparability

- The public development manifest was `85ad6d96fbf76ee64d9fb6339b3bf342b07128a2ebadc0a10f008c95dac01a48`. FreeHand 11E used Kit 5cf736f. G7 used 40357c9. We retained original scores without regrading the early archive.
- 11E used GPT-6.3 Astra High. G7 used GPT-6.3 Astra and GPT-6.2 Sol, High on the two routing tasks and XHigh elsewhere. GPT development solvers, any GPT reviewers and the GPT-6.2 Sol Medium rubric judge used SIWC personal subscription access. The submission uses the Kit endpoint. Same-family judgment and different task types limit generalization. The single older Neon result uses a different FreeHand revision.
- G7 solver calls, review and judged attempts include recovery from confirmed checkpoints. The initial batches yielded 19 normal Astra and 25 normal Sol results. Recovery required 16 and four additional attempts respectively. Targeted follow-ups added another six and seven attempts. The total of 91 excludes the early archive and historical experiments.
- The 0.40 cutoff is descriptive. The two reviewer groups were selected by task and findings. Comparing their means cannot estimate the effect of turning review on. No budget-matched all-task experiment isolates one code change. Trials on the same two routing tasks do not count as independent engineering projects.
- No licensed engineer reviewed or approved the designs for construction. The workflow comparison is an analytical reconstruction. Any alternative entry calculation is a sensitivity analysis with unchanged original scores.
- Reported usage omits unresolved requests. Personal subscription receipts do not give a measured dollar bill per run. The replay curves characterize recovery and selected retries. They cannot establish how a larger reasoning budget changes a single solve.

## Publication limits

The official exporter included private-key markers in application database state on four tasks. We excluded all four complete task records from public row-level files and both repository packages. The full-set aggregates still count them. No replacement outputs or redacted copies of the databases appear here. This repository supplies research snapshots and selected evidence only. It omits raw account configuration, individual trial logs, original task content, application snapshots and the historical Git object database.

The [competition entry](https://github.com/farrz901-art/farrz-ple) is maintained separately. Its selected model is `google-cloud/gemini-4-neon`. Cached offline protocol checks with synthetic responses do not establish live sponsored-model compatibility. The historical FreeHand source profiles are preserved for study. They are not the submitted endpoint configuration.
