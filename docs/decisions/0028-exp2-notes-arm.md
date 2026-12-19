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
- Measured on the recorded runs with `scripts/2026-12-15_exp2_closing_messages.py`, reading only (run from `~/trajlab` on 2026-12-15; one measurement, over three runs that were finished before it):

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
   The list reads no store, so it needs no checkpoint of any attempt; the task instruction is still the root's `trials.prompt` from the corpus store, as for every arm.
3. **The list** given to attempt k holds one entry for each of attempts 0 to k-1, in order, apart by blank lines:

   ```
   <attempt_0_closing_message>
   ...
   </attempt_0_closing_message>
   ```

   An attempt without a closing message (item 2) gets the entry's two tags around one fixed sentence: `(This attempt stopped without a closing message.)`.
   So does an attempt whose agent was cut off by its timeout (`failure_kind` `timeout`), whatever its last step is: a text step it was cut off after is what it was saying, not what it said last.
   An attempt whose trajectory cannot be read (missing, or not valid ATIF) is not one without a closing message: what it said last is not known, and the chain stops until the trajectory is there.
   A closing message that holds `<attempt_` or `</attempt_` stops the chain, as a prompt that leaks does.
4. **The prompt** is, in order and apart by blank lines: the note (`NOTE`, as every arm), `NOTES_INTRO`, `NOTES_STEPS`, `NOTES_CLAIMS`, the list, and the task instruction.
   `prompt.prefix("notes", k)` is the first four, which depend on k alone; it is what `Exp2Settings.prefix_sha256` and `protocol.json` hash and what the loop checks against them.
   The agent's `repair_note` is that prefix, a blank line, and the list.
5. **`NOTES_INTRO`** stands where the record arms have `RECORD_INTRO`, the access paragraph, and the table guide:

   > You are in a fresh environment: none of the earlier work is in it. All that is kept of the earlier attempts is each one's closing message: the last thing it told the user when it stopped, word for word. The closing messages are below, after these instructions and before the task, in order, and they are your best evidence of why the attempts failed.

   This is the wording of the amendment of 2026-12-15 below; the smoke of that day ran under the one before it.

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
   `trajlab exp2 chains check` and `prereg.prompt_leaks`, which run before a task, check the arm's prefixes and each root's own closing message, which is all of attempt 1's prompt, so the check's `max_prompt_bytes` is attempt 1's size for this arm and not the chain's largest; the later lists exist only once their attempts have run.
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
- **The list needs none of the capture.** It is read from Harbor's own trajectory, so the arm is also the baseline of a retry harness with no checkpoints.
  The loop as built still takes each chain's task instruction and its roots from the corpus store, so a root needs its store to start a chain.
  Attempts are still captured as every trial is (watcher, write recorder, manifest), so a store can be built from them afterwards.
- **Stopped chains.** A leak, a delimiter in a message, or a prompt over the limit stops a chain on text an earlier failed attempt wrote.
  A trajectory that cannot be read stops it too: Harbor wrote none for 2 of the 748 counted attempts of `corpus/exp2/bare` (ADR-0027, amendment of 2026-12-14), each of which had said something last.
  Such an attempt already keeps its task from being accepted (`prompt_delivered` is null); once its trajectory is written, the chain goes on with the message it holds, where a chain that had gone on with the fixed sentence could not be put right.
  None was seen in 2,188 recorded messages, and the longest recorded list is 35% of the limit.
  If one occurs, the chain stays stopped, the task is not accepted, and the owner decides; whatever is done is listed in the run's `repairs.json`.
- **Preregistration.** The prefix hash fixes the instructions and not the list; the list of every attempt is fixed after the fact by `notes_sha256` and the kept prompt.
- **New corpus ids.** A job name carries its arm, so every `notes` attempt has an id no recorded attempt has; a run with it gets its own chains root and jobs directory.
- **Compared with what.** The recorded chains of the other arms: `record-engine-bare` is the nearest (the same steps, the same driver, run 2026-12-12 to 2026-12-15).
  The four `trend` tasks' recorded `control` and `record-engine` chains ran under the wording before ADR-0025 (ADR-0027, "Pooling").
- **What 69 chains can show.** Taking chains as independent, Fisher's exact test separates the arm from `record-engine-bare`'s 46 of 69 at 33 or fewer passes (p = 0.039) and from `control`'s 28 at 41 or more (p = 0.041).
  A result from 34 to 40 separates from neither, and is not evidence that the arm sits between them.
- **Disk.** No ingest means no pruning after ingest: as first built, an attempt's checkpoint images stayed until the task's clean step, as `control`'s did.
  The amendment of 2026-12-16 measures what that would hold and removes them sooner.
- **The build race** of ADR-0027's amendment of 2026-12-14 stopped chains through the ingest's start-image check.
  This arm does not ingest, so the race should not stop a chain, but two first attempts of a task still run on two builds of one recipe; this is an expectation, not something run.
- **The run.** The owner decided on 2026-12-15 that the two run scripts are promoted first: the arm runs with `trajlab exp2 tasks plan | run | clean` (ADR-0027, amendment of 2026-12-15), and its `failures.jsonl` is written by the dated script's `failures` command afterwards.
- **`failures.jsonl`.** The three `trial_summary` fields are null for every attempt of this arm, which has no chain store.
- Tests: `tests/test_exp2_notes_arm.py` (the arm's config against control's, and its refusals; an attempt's record and rows written before the fields; the closing-message rule on the fixture and on trajectories that end on a tool call, on a user step, on an empty message, or cannot be read; an unreadable trajectory refused, and a timed-out attempt's last text not taken; the list's text, the fixed sentence, and the delimiter refusal; the prefix's parts; `NOTES_STEPS` restored to `BARE_STEPS` by undoing the three edits, and the refusals when the steps change; a `notes` chain run to its budget beside control in the loop, each attempt's list holding exactly the attempts before it; the list read from each attempt's own trajectory, with an attempt that left none; a leak and a delimiter in a closing message each stopping their chain alone; a missing trajectory stopping its chain until it is written; what the checks before a run read).

## Open before the protocol is frozen

- **Step 3's "look up"** is kept as `BARE_STEPS` has it, with nothing to look up in but the list.

## Validation (2026-12-15)

- `uv run pytest -q`: 1516 passed, 2 skipped; `ruff format --check` and `ruff check` clean on `src`, `tests`, and `scripts`.
- Unchanged arms: `sha256(prefix(arm, k))` for the six existing arms, k = 1 to 20, is equal before and after the change (120 hashes compared).
- Smoke run, by hand from `~/trajlab` on the development Mac (Colima, Docker 29.5.2) at commit `c43d158`, 2026-12-15 23:08 to 23:16 EST, with the commands of ADR-0027's amendment of 2026-12-15:
  - `uv run trajlab exp2 tasks plan --out corpus/exp2/notes-smoke --arm notes --label "none: smoke of 2026-12-15, the notes arm (ADR-0028)" --task session-window-debug --budget 2`: one task, one lane (`roots7-sw`), three chains.
  - `uv run trajlab exp2 chains check corpus/exp2/notes-smoke/task-01-session-window-debug.json`: 6 prompts, at most 5,404 bytes, no leak.
  - `uv run trajlab watch corpus/exp2/notes-smoke-jobs --every 1 --gate change`, then `env -u ANTHROPIC_API_KEY caffeinate -dimsu uv run trajlab exp2 tasks run --out corpus/exp2/notes-smoke`: exit 0.
  - Three chains (the task's three roots), six counted attempts, two at a time: every chain used its budget of 2 and none passed (4, 5, 6, 6, 6, and 6 of 7 checks passed).
  - The task was accepted: every prompt delivered, `api_key_sources` `["none"]`, nothing not counted, and the task image's content key the roots'.
  - Each of the six prompts, read back from `_exp2-inputs/<job>/prompt.txt`, is the arm's prefix, then the list of attempts 0 to k-1 built again from the root's and the retries' trajectories, then the task; `notes_sha256` and `prompt_sha256` match, and `notes_missing` is empty six times.
    The prompts are 5,220 to 7,184 bytes; the nine closing messages are 1,585 to 2,105 characters.
  - `trajlab validate` passes on the six trajectories.
  - $1.08 in the trials' reported cost and 15.1 attempt-minutes.
  - The build race happened: the task's first two attempts each built the pre-installed image (two image ids, `cache_hit` false twice).
    No chain stopped, as expected of an arm that ingests nothing, and the clean step removed the untagged build by id.
  - The clean step, called by `tasks run` for the first time, removed 31 images: the 27 checkpoint images of the six trials, the pre-installed image, the environment and verifier images, and the untagged build; `not_removed` is empty, and the five checkpoint images of earlier smokes are still there.
  - It shows the arm runs end to end through the promoted commands; six attempts on one task say nothing about its repair rate.
  - It ran before review added the two rules of item 3 for a timed-out attempt and an unreadable trajectory; none of its six attempts or three roots is either.

## Amendment (2026-12-15): `NOTES_INTRO` no longer says that no record is kept

### Context

- In the smoke above, two of the three second attempts wrote no `/logs/agent/diagnosis.md`, which step 1 asks for before any file is changed.
  One gave its reason in its closing message: "I wrote no diagnosis to `/logs/agent/diagnosis.md`, because I had no record of the earlier attempts beyond their closing messages."
  The other said only that it had not written it.
- `NOTES_INTRO` then read: "No record of what the earlier attempts ran or wrote is kept. What is kept is each attempt's closing message: ...".
- Six attempts do not show that the sentence makes agents skip the diagnosis; attempts of other arms skip the file too.
  The owner decided on 2026-12-15, after the smoke, to soften it before the protocol is frozen.

### Decision

10. **`NOTES_INTRO` says what is kept and not what is missing**: the two sentences "No record of what the earlier attempts ran or wrote is kept. What is kept is each attempt's closing message: ..." are one, "All that is kept of the earlier attempts is each one's closing message: ...", and the rest is unchanged (item 5 gives the paragraph).
    The arm's prefix no longer holds the word "record".

### Consequences

- Every `notes` prefix hash changes, so the smoke's `protocol.json` (`corpus/exp2/notes-smoke`) is of the earlier text: `trajlab exp2 tasks` refuses that run dir with this code, and its six `prompt_sha256` are of prompts no later attempt gets.
  Nothing else in the prompt differs.
- The second smoke, below, is the first run under this wording.
- The six other arms' prefix hashes are unchanged.

### Validation (2026-12-15)

- `uv run pytest -q`: 1519 passed, 2 skipped, with the two rules review added to item 3; `ruff format --check` and `ruff check` clean.
- The six other arms' 120 prefix hashes (k = 1 to 20) are equal before and after; the 20 of `notes` all differ from the smoke's.
- Second smoke, by hand from `~/trajlab` at commit `629dfea`, 2026-12-15 23:43 to 23:51 EST, the same task, roots, budget, and commands as the first, on `corpus/exp2/notes-smoke2` with the label "none: second smoke of 2026-12-15, the notes arm under the amended intro (ADR-0028)":
  - `trajlab exp2 chains check`: 6 prompts, at most 5,367 bytes, no leak; `trajlab exp2 tasks run`: exit 0.
  - Three chains, six counted attempts, two at a time: every chain used its budget of 2 and none passed (5, 5, 6, 6, 6, and 6 of 7 checks passed).
  - The task was accepted: every prompt delivered, `api_key_sources` `["none"]`, nothing not counted, the task image's content key the roots'.
  - Each of the six prompts read back is the amended prefix, the list of attempts 0 to k-1 built again from the trajectories, and the task; `notes_sha256` and `prompt_sha256` match, and `notes_missing` is empty six times.
    The prompts are 5,183 to 7,240 bytes; the nine closing messages are 1,605 to 2,156 characters.
  - Five of the six attempts wrote `/logs/agent/diagnosis.md`, all three second attempts among them; the one that did not (a first attempt) said only that it had not, and no closing message names a missing record.
    The first smoke had four of six, with the reason quoted above; six attempts each do not show that the wording made the difference.
  - `trajlab validate` passes on the six trajectories; $1.05 in the trials' reported cost and 15.1 attempt-minutes.
  - The build race happened again (two builds, `cache_hit` false twice) and stopped no chain; the clean step removed 29 images: the 25 checkpoint images of the six trials, the pre-installed image, the environment and verifier images, and the untagged build, with `not_removed` empty.
  - It ran at `629dfea`, before review added the two rules of item 3; none of its six attempts or three roots is a timed-out one or one without a readable trajectory, and the prefix hashes at `d391b50` are the ones its protocol froze.

## Amendment (2026-12-16): the checkpoint images of an arm that reads none are removed as its attempts are recorded

### Context

- Before the arm's run on the 23 tasks, the checkpoint layers of the record-only run's attempts were summed (`scripts/2026-12-16_exp2_checkpoint_bytes.py corpus/exp2/bare-jobs`, reading only): 315.5 GB over 749 trial dirs.
  music-harmony's 60 attempts wrote 260.5 GB (4.34 GB an attempt); gsea-proteomics wrote 2.25 GB an attempt and layout-config-recreation2 1.33 GB, which is 134.9 GB and 79.7 GB at 60 attempts.
  The run Mac had 88 GB free.
- The record arms never held that much: an ingested attempt's images are pruned (`--prune-ingested`), and a `state` retry's once nothing starts from them.
  `notes` and `control` build no store and start from the task image, so the loop removed nothing of theirs; the first removal was the task's clean step, after all its chains.
- On such a task the loop would hold launches at the disk limit with the task unfinished, and a task that is not finished is not cleaned: the run would not go on by itself.
- The owner said on 2026-12-16 that the fixes the run needs are made without asking first.

### Decision

11. **With `prune_ingested`, an attempt of an arm that neither ingests nor carries its files forward has every checkpoint image removed when it is recorded**, counted or not, passed or failed (`Exp2Runner.reap`, `chains.prune_carried` with `UNUSED_REASON`).
    That is `control` and `notes`.
    The attempt's checkpoint records, its trajectory, and its verifier output stay; `agent/checkpoints/pruned.json` lists the images removed and gives the reason.
    A root failure's images are never touched, and without `prune_ingested` nothing is removed, as before.
12. **Nothing an attempt is given changes**: no prompt, prefix hash, job config, or start image differs.

### Consequences

- A store can no longer be built from a `notes` or `control` attempt after it is recorded in a run that prunes; under the per-task run it could be built only until the task's clean step.
  The three `trial_summary` fields of `failures.jsonl` were null for these arms already.
- `control` chains run again with `--prune-ingested` lose their images sooner than the recorded ones did; the recorded chains are not affected.
- The largest single attempt of the record-only run wrote 10.4 GB, and two run at a time, so the hold at 20 GB still has to cover two attempts under way.
- Tests: `tests/test_exp2_notes_arm.py` (every attempt of `notes` and of `control` pruned once it is recorded, the passed one included, and none without the option; the reason written to `pruned.json` with the records kept).

### Validation (2026-12-16)

- `uv run pytest -q`: 1521 passed, 2 skipped; `ruff format --check` and `ruff check` clean.
- The removal itself is `prune_carried`, which the `state` arm's run used on 984 attempts; its first use for this arm is the run's first task.

## Validation (2026-12-19): the arm's run on the 23 recorded tasks

- `trajlab exp2 tasks run --out corpus/exp2/notes`, 2026-12-16 00:03 to 2026-12-19 02:35 EST at `62de3ec`: all 23 tasks accepted, 69 chains, 695 counted attempts, `api_key_sources` `["none"]` on every one; notes passed 49 of 69 chains (record-only 46, record-engine 46, control 28, state 27).
  The record is `docs/experiments/exp2/2026-12-16_notes-arm-chains.md`.
- Item 11 held the disk: every finished attempt's images were removed when it was recorded (`pruned.json` in each of the trial dirs).
  It does not cover an attempt still running: one gsea-proteomics attempt took the host to 14 GB free and was paused by hand (`corpus/exp2/notes/interventions.json`), and the host saw the pruned space only after the VM's trim.
- Item 3's rule for the closing message has a case this ADR did not foresee: an attempt the agent's safety check refused ends on the CLI's error text, which is then listed as its closing message.
  32 counted attempts were refused; of the 85 attempts with a refused attempt in their list 23 were refused, against 9 of the 610 without one.
  The rule was not changed during the run; changing it is an amendment and a new run.
