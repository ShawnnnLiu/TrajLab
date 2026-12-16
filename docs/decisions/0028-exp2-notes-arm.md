# ADR-0028: Exp 2 `notes` arm: the failed attempts' closing messages in the prompt, and no record

Status: proposed (2026-12-15).
Adds a seventh arm to ADR-0016, ADR-0022, ADR-0026, and ADR-0027 and changes none of the six they define.

## Context

- On the 23 tasks (69 chains), `record-engine` and `record-engine-bare` each passed 46 chains, `control` 28, and `state` 27 (`docs/experiments/exp2/2026-12-12_record-only-arm-chains.md`).
  The record-only arm showed that the derived views and the ready queries are not what helps.
- What is left to separate: whether a retry is helped by the evidence in the record (every command, output, and diff), or by knowing what the earlier attempts tried.
- The owner decided on 2026-12-15 that the last arm gives later retries a list of what the previous attempts tried in place of the record, and settled four points:
  - the list is each failed attempt's closing message, word for word, with no model or rule summarizing it;
  - the list goes in the prompt;
  - the protocol steps are the record-only arm's (`BARE_STEPS`), edited where they name the record;
  - the list is cumulative (attempts 0 to k-1), and the arm's id is `notes`.
- The owner also decided that day that step 4 keeps its comparison, reworded to point at the closing messages, in place of `control`'s step 4, which has none.
- Measured on the recorded runs with `scripts/2026-12-15_exp2_closing_messages.py`, reading only (run from `~/trajlab` on 2026-12-15):

  | Run | Chains | Roots | Counted attempts | End with a closing message | Message chars: median, p90, max | List chars for a chain's last attempt: median, p90, max |
  |---|---|---|---|---|---|---|
  | `corpus/exp2/bare` | 69 | 61 | 748 | 809 of 809 | 1,722; 2,293; 3,199 | 17,836; 39,041; 45,351 |
  | `corpus/exp2/state` | 69 | 61 | 984 | 1,044 of 1,045 | 1,632; 2,080; 3,059 | 29,864; 36,766; 41,068 |
  | `corpus/exp2/roots9` | 18 | 9 | 326 | 335 of 335 | 1,599; 1,959; 2,391 | 30,795; 37,057; 37,835 |

  - A closing message there is the trajectory's last step, when it is the agent's, has text, and has no tool calls.
    The one counted attempt without one ended on `ApiRateLimitError`.
    In no trial of those runs is the last text-only agent message followed by another step, so "the last text-only message" and "the last step" name the same message wherever one exists.
  - The existing leak check (`trajlab.exp2.leaks`, with the chain's root as the source of the needles) flags none of the 2,188 messages, and none holds the list's delimiter.
  - The largest list is 45,351 characters; the prompt limit is 130,048 bytes (`loop.MAX_PROMPT_BYTES`).
- The loop refuses a prompt whose prefix is not the preregistered one: `prompt.prefix(arm, k)` depends on the arm and k alone, and `Exp2Settings.prefix_sha256` and the per-task driver's `protocol.json` fix its hash.
  A list of closing messages depends on the chain, so it cannot be part of that prefix.
- Exp 1's `traj-text` arm is the precedent for chain-dependent text between the note and the instruction (`trajlab.capture.repair.repair_instruction`).

## Decision

0. **Scope.** Exp 2 chains run with the arm `notes`, from this ADR's acceptance.
   The prompts, prefix hashes, job configs, and stores of the six existing arms are unchanged.
1. **The arm.** `notes` is an `Exp2Arm` outside `RECORD_ARMS`, `ENGINE_ARMS`, and `NO_VIEWS_ARMS`.
   It has no chain store, no ingest, no query server, no mount, and no carried state: its job config is `control`'s, on the task image.
   `ArmConfig.carries_notes` is true for it and false for every other arm; a config written before the field reads as false.
   `EXP2_ARMS` stays the three preregistered arms; the arm runs where it is named.
2. **A closing message** is the last step of a trial's `agent/trajectory.json` when that step's source is the agent, its message is text that is not empty once stripped, and it has no tool calls.
   The message is taken as the trajectory holds it, with leading and trailing whitespace removed and nothing else changed.
   It is read from the trial dir through `trajlab.atif.load`: the root failure's from the corpus job, each retry's from the run's jobs dir.
   No store is read, so the arm needs no checkpoint of any attempt.
3. **The list** given to attempt k holds one entry for each of attempts 0 to k-1, in order, apart by blank lines:

   ```
   <attempt_0_closing_message>
   ...
   </attempt_0_closing_message>
   ```

   An attempt without a closing message (item 2) gets the entry's two tags around one fixed sentence: `(This attempt stopped without a closing message.)`.
   A closing message that holds `<attempt_` or `</attempt_` stops the chain, as a prompt that leaks does.
4. **The prompt** is, in order and apart by blank lines: the note (`NOTE`, as every arm), `NOTES_INTRO`, `NOTES_STEPS`, `NOTES_CLAIMS`, the list, and the task instruction.
   `prompt.prefix("notes", k)` is the first four, which depend on k alone; it is what `Exp2Settings.prefix_sha256` and `protocol.json` hash and what the loop checks against them.
   The agent's `repair_note` is that prefix, a blank line, and the list.
5. **`NOTES_INTRO`** stands where the record arms have `RECORD_INTRO`, the access paragraph, and the table guide:

   > You are in a fresh environment: none of the earlier work is in it. No record of what the earlier attempts ran or wrote is kept. What is kept is each attempt's closing message: the last thing it told the user when it stopped, word for word. The closing messages are below, after these instructions and before the task, in order, and they are your best evidence of why the attempts failed.

6. **`NOTES_STEPS` is `BARE_STEPS` with three phrases replaced** (`NOTES_STEP_EDITS`, made as `BARE_STEP_EDITS` is: each phrase must occur exactly once, or the module raises), and nothing else changed:

   | In step | `BARE_STEPS` | `NOTES_STEPS` |
   |---|---|---|
   | 1 | Diagnose from the record, before anything else. Read from the record what each attempt did, how it ended, and what it wrote into its files, and work out | Diagnose from the closing messages, before anything else. Read in them what each attempt says it did, how it ended, and what it says it did not do or did not check, and work out |
   | 1 | the evidence for it (the attempt and step_idx) | the evidence for it (the attempt) |
   | 4 | compare your deliverables with the failed attempts' versions: a result | compare what you did with what the failed attempts say they did: a result |

   Steps 2 and 3 are `BARE_STEPS`' byte for byte, including "do not submit a fix that an earlier attempt submitted".
   `NOTES_CLAIMS` is `CLAIMS` with "Every attempt in the record FAILED" replaced by "Every attempt below FAILED".
   The steps as the agent reads them:

   > Work in this order:
   > 1. Diagnose from the closing messages, before anything else. Read in them what each attempt says it did, how it ended, and what it says it did not do or did not check, and work out the most likely reasons the previous attempts failed. Before you change any file, write them to /logs/agent/diagnosis.md: each suspected cause, the evidence for it (the attempt), every fix and every reading of the task the attempts already tried for it and what came of each, and how you will check it.
   > 2. List every requirement in the task, each with a check you can run that would fail if the requirement were not met. Whatever checks the failed attempts ran, they did not catch why the attempt failed, so those checks passing proves little: add checks for the cases they did not cover, including inputs other than the ones provided. If attempts ran the same check, saw it pass, and still failed, the check is wrong, not only the fix: build it again so that it differs in what it measures, the inputs it uses, or the conditions it runs under.
   > 3. Fix, run the checks, and repeat until they all pass. Before you try an approach, look up whether an earlier attempt tried it and what came of it: do not submit a fix that an earlier attempt submitted. Stay with a suspected cause while there is a fix or a reading of the task for it that no attempt has tried, and move to another cause only when there is none left.
   > 4. Before finishing, run every check again, and compare what you did with what the failed attempts say they did: a result that matches a failed one fails again, so if yours matches one in the part your diagnosis blames, change that part first. If you would have to say a requirement is untested, test it instead.
   >
   > Every attempt below FAILED, so treat what it concluded as a claim to check, not as a fact: a requirement it called impossible, a reading of the task it settled on, a check it said passed.

7. **The whole prompt is checked at launch, as every arm's is**: its size against `MAX_PROMPT_BYTES` and its text against the root's needles (`leaks.leaks`), the list included.
   A prompt that is too long or leaks stops the chain; the list is never cut and an entry is never dropped or replaced to make it pass.
   `trajlab exp2 chains check` and `prereg.prompt_leaks`, which run before a task, check the arm's prefixes and each root's own closing message, which is all of attempt 1's prompt; the later lists exist only once their attempts have run.
8. **What an attempt records.** `AttemptLaunch` and `AttemptResult` get `notes_sha256` (of the list as given) and `notes_missing` (the attempts whose entry is the fixed sentence), both set exactly for this arm and absent from rows written before.
   The whole prompt is kept as it is for every arm (`_exp2-inputs/<job>/prompt.txt`, `prompt_sha256`, `prompt_delivered`).
   The report gives each attempt of the arm its `notes_missing`.
9. **Code.** The closing-message rule and the list's text live in `src/trajlab/exp2/notes.py`; the prompt's constants in `trajlab.exp2.prompt`; the loop builds the list in `Exp2Runner._prompt` from the chain's counted attempts; `trajlab.exp2.prereg.known_prompt` is what the checks before a run read.
   The arm runs through `trajlab exp2 chains` and `trajlab exp2 tasks` (ADR-0027, amendment of 2026-12-15), which take any `Exp2Arm` and ask a query tool only of engine arms.

## Consequences

- **What the arm isolates.** Against `record-engine-bare` it differs in the evidence alone: the steps are the same but for three phrases, and both start in the task image.
  Against `control` it differs in the list and in the steps, as every record arm does.
- **What the list is.** It is each attempt's own account, written before it knew it had failed: it can claim a check passed that did not, and it does not hold approaches the attempt tried and abandoned unless the message names them.
  That is the arm's point, and the paper must describe the list as the agents' closing messages, not as a list of what the attempts did.
- **Later entries are written by agents that read earlier ones.** A retry's closing message is written under this arm's prompt, so the list of a long chain is not what the same attempts would have written under another arm; the measurements above are of messages written under other arms' prompts.
- **It needs none of the capture.** The list is read from Harbor's own trajectory, so the arm is also the baseline of a retry harness with no checkpoints and no store.
  Attempts are still captured as every trial is (watcher, write recorder, manifest), so a store can be built from them afterwards.
- **Stopped chains.** A leak, a delimiter in a message, or a prompt over the limit stops a chain on text an earlier failed attempt wrote.
  None was seen in 2,188 recorded messages, and the longest recorded list is 35% of the limit.
  If one occurs, the chain stays stopped, the task is not accepted, and the owner decides; whatever is done is listed in the run's `repairs.json`.
- **Preregistration.** The prefix hash fixes the instructions and not the list; the list of every attempt is fixed after the fact by `notes_sha256` and the kept prompt.
- **New corpus ids.** A job name carries its arm, so every `notes` attempt has an id no recorded attempt has; a run with it gets its own chains root and jobs directory.
- **Compared with what.** The recorded chains of the other arms: `record-engine-bare` is the nearest (the same steps, the same driver, run 2026-12-12 to 2026-12-15).
  The four `trend` tasks' recorded `control` and `record-engine` chains ran under the wording before ADR-0025 (ADR-0027, "Pooling").
- **What 69 chains can show.** Taking chains as independent, Fisher's exact test separates the arm from `record-engine-bare`'s 46 of 69 at 33 or fewer passes (p = 0.039) and from `control`'s 28 at 41 or more (p = 0.041).
  A result from 34 to 40 separates from neither, and is not evidence that the arm sits between them.
- **Disk.** No ingest means no pruning after ingest: an attempt's checkpoint images stay until the task's clean step, as `control`'s do.
  The peak for one task under the per-task driver has not been measured for an arm that does not ingest.
- **The build race** of ADR-0027's amendment of 2026-12-14 stopped chains through the ingest's start-image check.
  This arm does not ingest, so the race should not stop a chain, but two first attempts of a task still run on two builds of one recipe; this is an expectation, not something run.
- **The run.** The owner decided on 2026-12-15 that the two run scripts are promoted first: the arm runs with `trajlab exp2 tasks plan | run | clean` (ADR-0027, amendment of 2026-12-15), and its `failures.jsonl` is written by the dated script's `failures` command afterwards.
- **`failures.jsonl`.** The three `trial_summary` fields are null for every attempt of this arm, which has no chain store.
- Tests: `tests/test_exp2_notes_arm.py` (the arm's config against control's, and its refusals; an attempt's record and rows written before the fields; the closing-message rule on the fixture and on trajectories that end on a tool call, on a user step, on an empty message, or cannot be read; the list's text, the fixed sentence, and the delimiter refusal; the prefix's parts; `NOTES_STEPS` restored to `BARE_STEPS` by undoing the three edits, and the refusals when the steps change; a `notes` chain run to its budget beside control in the loop, each attempt's list holding exactly the attempts before it; the list read from each attempt's own trajectory, with an attempt that left none; a leak and a delimiter in a closing message each stopping their chain alone; what the checks before a run read).

## Open before the protocol is frozen

- **Step 3's "look up"** is kept as `BARE_STEPS` has it, with nothing to look up in but the list.
