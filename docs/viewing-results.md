# Viewing results with `trajlab trace`

`trajlab trace` serves a website that reads trial dirs from disk and shows each trial call by call: what the agent said and ran, what each call changed on disk, and, for repairs, what the repair was given and which attempt it repairs.
It reads; it never changes a trial dir. The only files it writes are labels, under `--labels` (default `corpus/labels/`, git-ignored).

It works on any machine with this repo, pointed at any folder of results. Nothing has to be uploaded anywhere.

## Run it

```bash
git pull && uv sync
uv run trajlab trace /path/to/results                      # one folder
uv run trajlab trace corpus/jobs /srv/trajlab/dean-exp-runs  # several; jobs from all of them
uv run trajlab trace /path/to/results --port 8766          # if 8765 is taken
```

It listens on `127.0.0.1` only. From a laptop, forward the port and open the site locally:

```bash
ssh -L 8765:localhost:8765 <user>@<server>   # then open http://localhost:8765
```

Run it inside `tmux` on a server so a dropped SSH connection does not stop it.

## What it finds

A folder can be a jobs dir (`corpus/jobs`), one job dir, or any folder above them: job dirs are found up to 6 levels down, so runner layouts such as `<exp>/<group>/<run>/jobs/<job>/<trial>/` work too.
A job is a Harbor job dir: a dir whose subdirs have Harbor's trial `config.json` and an `agent/` dir.
Each job is listed under its dir's name; when two folders hold jobs of the same name, the later one is listed as `<folder>~<job>`.

What each trial shows depends on how it was run:

| Run with | Calls and messages | What changed on disk | Attempts tab |
|---|---|---|---|
| `trajlab run` with the watcher (`trajlab watch`) | yes | per call: paths, and with `--extras` diffs | for `trajlab repair` jobs |
| `trajlab run` on Waypoint (ADR-0017) | yes | the save at the end, as one final event | for `trajlab repair` jobs |
| Dean's runner (`scripts/2026-11-02_dean_sysman_script.py`) | yes | the save at the end, as one final event | Pass@k iterations, `context`, `context_files` |
| `~/waypoint-exp/run_trial.py` (the revised runner) | yes | the save at the end | second attempts made with `export` |
| plain `harbor run` | yes | nothing | no |

## Repairs: the Attempts tab and side-by-side compare

For a trial that started from another one, the **Attempts** tab shows:

- the attempt it repairs, with a link to it;
- what it was given before it started: the note or context put before the task, the transcript or conversation it loaded, and the files or checkpoint it started from, each linked to the event of the earlier attempt that holds that state;
- the prompt exactly as the agent received it (the trajectory's first user message).

For a first attempt, it lists the attempts that started from it.
**Compare** puts the two runs side by side, with their tool calls and changed files (`#/pair/<jobA>/<a>/<jobB>/<b>`).

The earlier attempt is linked only when it is also under one of the folders the site serves, so serve a folder above both (for `trajlab repair`, the jobs dir that holds the source job and `_repair-inputs/`).

## Waypoint saves

A trial run on Waypoint records where its save is; the save itself is not in the trial dir.
The site reads it from the host: `<session>/checkpoints/<id>/upper/` (what the run changed) against `<session>/original/` (the start image), and shows every changed path with diffs as the trace's last event.
The save's running programs (`criu/`) are not read.

**Access.** The user running `trajlab trace` must be able to read the session dirs.
Dean's state dir (`/srv/trajlab/dean-waypoint`) is readable by the `trajlab` group.
ADR-0017's runbook makes `/srv/trajlab/waypoint` root-only (`chmod 700`), because a save can hold an API key (decision 5); against those saves the site says the session is not readable.
Giving the viewer read access (for example the `trajlab` group, `g+rX`) is a change to that decision and is for the team to make; do not run the site as root.
Even with access, a few dirs inside a save are root-only (often `/root`); the site lists them instead of their changes.

**Results copied from another machine.** A trial keeps the absolute path its save had where it ran.
Copy the session dirs too, and tell the site where they are now:

```bash
uv run trajlab trace /path/to/results --waypoint-state /path/to/copied-state
```

It then looks for each session as `<dir>/sessions/<id>` or `<dir>/<id>`. `--waypoint-state` can be given more than once.
A session needs both `original/` and its checkpoint's `upper/`; together they are several GB per trial.

**Saves made after the tests.** Dean's runner saves after the verifier has run, so for tasks whose tests run in the agent's own environment the save can hold `/tests` and the verifier's output; the site says so on each such save.
Tasks with a separate verifier environment (cad-model is one) leave neither in the save.

## Limits

- **Checkpoint snapshots need Docker and the checkpoint images.** For watcher trials, opening a file that the recorded diffs cannot rebuild reads it from the `trajlab-checkpoint:*` image with `docker run`. Without the image, or without Docker, the site says so; diffs, paths, and everything else still show.
- **Large saves are capped like the watcher's records**: at most 500 paths listed and 50 files diffed per save, quiet paths before package and cache dirs; the full count is shown. The file view opens listed paths only.
- **Not visible without root**: an overlay "opaque" directory (removed, then made again) is marked by a root-only xattr, so files of the start image under one may look unchanged.
- **Keys are masked** (`sk-ant-…`) in diffs and file views of a save, not in trajectories.
- **Sharing outside the server**: the site has no login. Keep it on `127.0.0.1` and share by `ssh -L`; anything public needs an access layer in front of it.
