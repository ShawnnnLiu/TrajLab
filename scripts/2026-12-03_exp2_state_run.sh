#!/bin/sh
# Run the Exp 2 `state` arm's chains (ADR-0026) on the 23 tasks whose control and record-engine
# chains are recorded, batch by batch, cheapest tasks first; run note
# docs/experiments/exp2/2026-12-03_state-arm-chains.md.
#
# For each batch named on the command line (1 to 9; 4 to 9 are one task each): build and verify its roots' images
# (scripts/2026-12-03_exp2_state_roots.py verify), write the plans from the roots verified so
# far, check every prompt for leaks, run the chains two attempts at a time
# (scripts/2026-11-10_exp2_passk_chains.py run --prune-ingested), and remove the images of the
# tasks whose chains are all over. A batch whose check reports a leak, or whose plan is empty,
# is skipped. Restartable: verify and run both resume from disk.
#
# Needs Docker and a watcher on the jobs dir; run by hand from ~/trajlab:
#
#     caffeinate -dimsu uv run trajlab watch corpus/exp2/state-jobs --every 1 --gate change &
#     env -u ANTHROPIC_API_KEY caffeinate -dimsu sh scripts/2026-12-03_exp2_state_run.sh 1 2 3 4 5 6 7 8 9
#
# `touch corpus/exp2/state/batch-<n>.json.stop` stops a batch after the attempts under way;
# `touch corpus/exp2/state/stop` also keeps the batches after it from starting.
set -u

OUT=corpus/exp2/state
JOBS=corpus/exp2/state-jobs
LOGS=$OUT/logs
ROOTS=scripts/2026-12-03_exp2_state_roots.py
CHAINS=scripts/2026-11-10_exp2_passk_chains.py
PLANS="corpus/exp2/trend/plan.json corpus/exp2/roots2/plan.json corpus/exp2/roots3/plan.json \
corpus/exp2/roots4/plan.json corpus/exp2/roots5/plan.json corpus/exp2/roots6/plan.json \
corpus/exp2/roots7/plan.json corpus/exp2/roots8/plan.json corpus/exp2/roots9/plan.json \
corpus/exp2/roots10/plan.json corpus/exp2/roots11/plan.json corpus/exp2/roots13/plan.json"

B1="session-window-debug foodstuff-beta-activity protein-autointerp-disulfide roy-polymorph-cn \
payments-pipeline-fix mvcc-lsm-compaction"
B2="wal-recovery-ordering bun-sourcemap-leak cargo-flight-dispatch atrx-vep-crispr \
freecad-platform-drawing glycan-ms2-elucidation"
B3="layout-config-recreation2 production-planning html-js-filter biped-contact-dynamics \
music-harmony"
# One task a batch from here: on 2026-12-04 verifying six tasks' roots at once filled the host
# disk with their images before a chain ran (run note, "Batch 4").
B4="gsea-proteomics"
B5="freecad-impeller"
B6="ontology-kg-querying"
B7="vf2-speedup-networkx"
B8="ks-solver-cpp"
B9="freecad-spring-clip"

# Roots whose rebuilt state did not re-grade as the root did, read and accepted (run note,
# "Rebuilt roots").
ACCEPT="payments-pipeline-fix__G5pzazW"

mkdir -p "$LOGS"
# Pruned images free space in the VM only; hand it back to the host every half hour.
(while :; do sleep 1800; colima ssh -- sudo fstrim -a >/dev/null 2>&1; done) &
trim=$!
trap 'kill $trim 2>/dev/null' EXIT
for n in "$@"; do
    if [ -e "$OUT/stop" ]; then
        echo "$(date) $OUT/stop exists: batch $n not started"
        break
    fi
    eval "tasks=\$B$n"
    # Batches 4 to 9: the images of the roots verified on 2026-12-04 were removed after the disk
    # filled (run note, "Batch 4"), so their roots are built and verified again, as `-r1` jobs.
    rerun=0
    [ "$n" -ge 4 ] && rerun=1
    echo "$(date) batch $n: verify $tasks"
    # shellcheck disable=SC2086
    uv run python $ROOTS verify $PLANS --out $OUT --jobs-dir $JOBS --hold-below-gb 30 \
        --rerun $rerun --task $tasks \
        >>"$LOGS/verify-batch-$n.jsonl" 2>>"$LOGS/verify-batch-$n.err"
    # shellcheck disable=SC2086
    uv run python $ROOTS plan $PLANS --out $OUT \
        --batch $B1 --batch $B2 --batch $B3 --batch $B4 --batch $B5 --batch $B6 --batch $B7 \
        --batch $B8 --batch $B9 --accept $ACCEPT 2>>"$LOGS/plan.err"
    plan=$OUT/batch-$n.json
    if ! uv run python $CHAINS check "$plan" >"$LOGS/check-batch-$n.jsonl" 2>>"$LOGS/plan.err"; then
        echo "$(date) batch $n: check failed; see $LOGS/plan.err"
        continue
    fi
    if grep -vq '"leaks": {}' "$LOGS/check-batch-$n.jsonl" || [ ! -s "$LOGS/check-batch-$n.jsonl" ]; then
        echo "$(date) batch $n: a prompt leaks or the plan is empty; see $LOGS/check-batch-$n.jsonl"
        continue
    fi
    echo "$(date) batch $n: run"
    uv run python $CHAINS run "$plan" --chains-root $OUT --jobs-dir $JOBS \
        --max-running 2 --hold-below-gb 20 --prune-ingested >>"$LOGS/run-batch-$n.log" 2>&1
    uv run python $CHAINS report "$plan" --chains-root $OUT --jobs-dir $JOBS \
        >"$OUT/report-batch-$n.json" 2>>"$LOGS/plan.err"
    echo "$(date) batch $n: clean"
    # shellcheck disable=SC2086
    uv run python $ROOTS clean --out $OUT --jobs-dir $JOBS --task $tasks \
        >>"$LOGS/clean.jsonl" 2>>"$LOGS/plan.err"
    colima ssh -- sudo fstrim -a >/dev/null 2>&1 || true
    echo "$(date) batch $n: done"
done
