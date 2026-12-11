"""The `record-engine-raw` arm (ADR-0027): record-engine on a chain store built without the
derived views. Its store has the tables alone and is never given the views, its prompt names no
view and every query in it runs on such a store, the loop seeds, serves, and ingests it as it
does record-engine, and the arms that ran before it are left as they were."""

from pathlib import Path
from typing import Any

import duckdb
import pytest
from pydantic import ValidationError

from tests.test_contracts_exp2 import COMMIT, attempt
from tests.test_contracts_exp2 import settings as contract_settings
from tests.test_exp2_chain import RETRY_ID, as_attempt, copy_trial, memory_images
from tests.test_exp2_loop import (
    FakeHarbor,
    chain_of,
    make_corpus,
    make_runner,
    make_settings,
    run_until_done,
)
from tests.test_store_build import TRIAL_ID, all_images
from trajlab.contracts import (
    ENGINE_ARMS,
    NO_VIEWS_ARMS,
    NO_VIEWS_DERIVED,
    RECORD_ARMS,
    ArmConfig,
    AttemptResult,
)
from trajlab.exp2 import chain as chains
from trajlab.exp2.arms import arm_config, engine_config
from trajlab.exp2.prompt import (
    BARE_STEP_EDITS,
    BARE_STEPS,
    CLAIMS,
    ENGINE_ACCESS,
    ENGINE_DESCRIPTIONS,
    QUERY_COMMAND,
    QUESTIONS,
    QUESTIONS_HEADER,
    RAW_DIFFS_PER_ATTEMPT,
    RAW_GUIDE,
    RAW_GUIDE_REST,
    RAW_PATHS_PER_ATTEMPT,
    RAW_QUESTIONS,
    RAW_TABLE_GUIDE,
    RECORD_INTRO,
    RECORD_STEPS,
    PromptError,
    bare_steps,
    note,
    prefix,
    record_text,
)
from trajlab.store import schema
from trajlab.store.build import build_trial, store_meta
from trajlab.store.derive import VIEWS, derived_id
from trajlab.store.describe import columns, describe, relations
from trajlab.store.export import ExportError, export, verify
from trajlab.store.query import run_query

RAW = "record-engine-raw"
BARE = "record-engine-bare"
VIEW_NAMES = {view.name for view in VIEWS}
FAST: dict[str, Any] = {"timeout_s": 30.0}


def views_in(store: Path) -> set[str]:
    with schema.connect(schema.record_path(store), read_only=True) as con:
        found = con.execute(
            "SELECT view_name FROM duckdb_views() WHERE NOT internal AND NOT temporary"
        ).fetchall()
    return {name for (name,) in found}


@pytest.fixture
def corpus_store(tmp_path: Path) -> Path:
    root = as_attempt(copy_trial(tmp_path / "corpus-job"))
    store = tmp_path / "corpus-store"
    build_trial(root, store, images=all_images(), work_dir=tmp_path / "work")
    return store


@pytest.fixture
def raw_chain(corpus_store: Path, tmp_path: Path) -> Path:
    """A raw chain's store holding its root failure and one failed retry."""
    store = tmp_path / "raw" / "store"
    chains.seed_store(corpus_store, store, TRIAL_ID, views=False)
    retry = as_attempt(copy_trial(tmp_path / "job-a1"), trial_id=RETRY_ID, first="Retry 1.\n")
    result = chains.ingest(
        retry,
        store,
        trial_id=RETRY_ID,
        attempt_idx=1,
        parent_trial_id=TRIAL_ID,
        work_dir=tmp_path / "work",
        bundle_out=None,
        open_images=memory_images,
        views=False,
    )
    assert result.ok, result.error
    return store


# -- the arm ----------------------------------------------------------------------------------


def test_the_arm_is_record_engine_without_the_views() -> None:
    raw, engine = arm_config(RAW), arm_config("record-engine")  # type: ignore[arg-type]
    assert RAW in RECORD_ARMS and RAW in ENGINE_ARMS and {RAW, BARE} == NO_VIEWS_ARMS
    assert (raw.views, engine.views) == (False, True)
    assert raw.model_dump(exclude={"arm", "views"}) == engine.model_dump(exclude={"arm", "views"})
    assert ArmConfig.model_validate_json(raw.model_dump_json()) == raw
    with pytest.raises(ValidationError, match="without views exactly"):
        ArmConfig.model_validate(engine.model_dump() | {"views": False})
    with pytest.raises(ValidationError, match="without views exactly"):
        ArmConfig.model_validate(raw.model_dump() | {"views": True})
    # A config written before the field reads as one with the views.
    old = engine.model_dump(mode="json")
    del old["views"]
    assert ArmConfig.model_validate(old) == engine


def test_every_engine_arm_of_a_run_gets_its_query_caps() -> None:
    capped = arm_config("record-engine", cap=7, timeout_s=3.0)
    raw = engine_config(RAW, capped)  # type: ignore[arg-type]
    assert (raw.arm, raw.views, raw.query_cap, raw.query_timeout_s) == (RAW, False, 7, 3.0)
    assert engine_config("record-engine", capped) is capped
    assert engine_config("control", capped) == arm_config("control")
    assert engine_config(RAW, None) == arm_config(RAW)  # type: ignore[arg-type]


def test_a_raw_attempt_records_queries_and_needs_its_label() -> None:
    fields = {"queries": 3, "query_tool_ready": True, "preregistration": COMMIT, "bundle": None}
    result = attempt(2, arm=RAW, **fields)
    assert AttemptResult.model_validate_json(result.model_dump_json()) == result
    with pytest.raises(ValidationError, match="committed preregistration"):
        attempt(2, arm=RAW, **(fields | {"preregistration": None}))
    with pytest.raises(ValidationError, match="holds exactly the attempts before it"):
        attempt(2, arm=RAW, **fields, store_trials=())


def test_the_settings_name_the_arms_whose_stores_differ() -> None:
    arms = ("control", "record-engine", RAW)
    hashes = {f"{arm}/{k}": "a" * 64 for arm in arms for k in (1,)}
    found = contract_settings(arms=arms, prefix_sha256=hashes, arm_derived={RAW: NO_VIEWS_DERIVED})
    assert found.arm_derived == {RAW: NO_VIEWS_DERIVED}
    with pytest.raises(ValidationError, match="arm_derived"):
        contract_settings(arms=arms, prefix_sha256=hashes)
    with pytest.raises(ValidationError, match="arm_derived"):
        contract_settings(arm_derived={RAW: NO_VIEWS_DERIVED})
    # Raw alone still needs the query settings.
    alone = {f"{RAW}/1": "a" * 64}
    with pytest.raises(ValidationError, match="query settings exactly"):
        contract_settings(
            arms=(RAW,), prefix_sha256=alone, arm_derived={RAW: NO_VIEWS_DERIVED}, query=None
        )


# -- the store --------------------------------------------------------------------------------


def test_a_store_without_views_has_the_tables_and_their_comments(tmp_path: Path) -> None:
    store = tmp_path / "store"
    schema.create_store(store, store_meta(views=False))
    assert views_in(store) == set()
    with schema.connect_agent(store) as con:
        assert schema.read_meta(con).derived == NO_VIEWS_DERIVED
        tables = {
            name
            for (name,) in con.execute(
                "SELECT table_name FROM information_schema.tables WHERE table_schema = 'main'"
            ).fetchall()
        }
        assert tables == set(relations(views=False))
        comments = con.execute(
            "SELECT table_name, column_name, comment FROM duckdb_columns() WHERE NOT internal"
        ).fetchall()
        text = describe(con)
    assert comments and all(comment for _, _, comment in comments)
    assert not any(name in str(comment) for _, _, comment in comments for name in VIEW_NAMES)
    assert [line[3:] for line in text.splitlines() if line.startswith("## ")] == relations(
        views=False
    )
    schema.create_store(store, store_meta(views=False))  # again: the store is as asked


def test_a_store_is_never_converted_between_with_and_without_views(tmp_path: Path) -> None:
    raw, full = tmp_path / "raw", tmp_path / "full"
    schema.create_store(raw, store_meta(views=False))
    schema.create_store(full, store_meta())
    with pytest.raises(schema.StoreError, match="built without the derived views"):
        schema.create_store(raw, store_meta())
    with pytest.raises(schema.StoreError, match="not converted"):
        schema.create_store(full, store_meta(views=False))
    # `trajlab store derive` would otherwise put the views back.
    with pytest.raises(schema.StoreError, match="they are not added to it"):
        schema.replace_views(raw, store_meta())
    assert views_in(raw) == set() and views_in(full) == VIEW_NAMES
    with schema.connect(schema.record_path(full), read_only=True) as con:
        assert schema.read_meta(con).derived == derived_id()


def test_a_raw_chain_is_seeded_and_ingested_without_views(
    corpus_store: Path, raw_chain: Path
) -> None:
    assert views_in(corpus_store) == VIEW_NAMES and views_in(raw_chain) == set()
    assert chains.store_trials(raw_chain) == (TRIAL_ID, RETRY_ID)
    for table in chains.TRIAL_TABLES:
        sql = f"SELECT * FROM {table} WHERE trial_id = '{TRIAL_ID}' ORDER BY ALL"
        with schema.connect(schema.record_path(corpus_store), read_only=True) as con:
            expected = con.execute(sql).fetchall()
        with schema.connect(schema.record_path(raw_chain), read_only=True) as con:
            assert con.execute(sql).fetchall() == expected, table
            assert schema.read_meta(con).derived == NO_VIEWS_DERIVED


def test_an_ingest_that_expects_views_is_refused(corpus_store: Path, tmp_path: Path) -> None:
    store = tmp_path / "store"
    chains.seed_store(corpus_store, store, TRIAL_ID, views=False)
    retry = as_attempt(copy_trial(tmp_path / "job-a1"), trial_id=RETRY_ID, first="Retry 1.\n")
    result = chains.ingest(
        retry,
        store,
        trial_id=RETRY_ID,
        attempt_idx=1,
        parent_trial_id=TRIAL_ID,
        work_dir=tmp_path / "work",
        bundle_out=None,
        open_images=memory_images,
    )
    assert not result.ok and "built without the derived views" in (result.error or "")
    assert chains.store_trials(store) == (TRIAL_ID,) and views_in(store) == set()


def test_a_store_without_views_has_no_bundle(raw_chain: Path, tmp_path: Path) -> None:
    out = tmp_path / "bundle"
    with pytest.raises(ExportError, match="it has no bundle"):
        export(raw_chain, out)
    assert not out.exists() and not list(tmp_path.glob(".bundle.*"))
    out.mkdir()
    assert verify(raw_chain, out) == [
        f"{raw_chain} was built without the derived views (ADR-0027); it has no bundle"
    ]


# -- the prompt -------------------------------------------------------------------------------


def test_the_raw_prompt_is_record_engines_but_for_the_guide_and_three_questions() -> None:
    raw, engine = record_text(RAW), record_text("record-engine")  # type: ignore[arg-type]
    for shared in (ENGINE_ACCESS, RECORD_STEPS, ENGINE_DESCRIPTIONS):
        assert shared in raw and shared in engine
    assert not any(name in raw for name in VIEW_NAMES)
    assert all(name in engine for name in ("trial_summary", "step_flags", "path_versions"))
    assert (RAW_QUESTIONS[0], RAW_QUESTIONS[4]) == (QUESTIONS[0], QUESTIONS[4])
    for index in (1, 2, 3):
        assert RAW_QUESTIONS[index].text != QUESTIONS[index].text
        assert len(RAW_QUESTIONS[index].queries) == len(QUESTIONS[index].queries)
    for flag in ("is_test_command", "names_prompt_path", "is_mutating", "has_error_marker"):
        assert flag not in raw
    assert prefix(RAW, 2) != prefix("record-engine", 2)  # type: ignore[arg-type]
    assert prefix(RAW, 2).startswith("2 previous attempt(s)")  # type: ignore[arg-type]


def test_the_raw_guide_names_the_relations_of_a_store_without_views(raw_chain: Path) -> None:
    with schema.connect_agent(raw_chain) as con:
        for entry in RAW_GUIDE:
            found = {name for name, _ in columns(con, entry.table)}
            named = {column.split(" = ")[0] for column in entry.columns}
            assert named <= found, (entry.table, named - found)
    rest = set(RAW_GUIDE_REST.split(":")[0].split(", "))
    assert {entry.table for entry in RAW_GUIDE} | rest == set(relations(views=False))


def test_every_query_the_raw_arm_is_given_runs_through_the_query_tool(raw_chain: Path) -> None:
    answers = {}
    for question in RAW_QUESTIONS:
        for sql in question.queries:
            outcome = run_query(raw_chain, sql, **FAST)
            assert outcome.error is None, (sql, outcome.error)
            answers[sql] = outcome.rows
    assert all(answers[sql] for question in RAW_QUESTIONS[:4] for sql in question.queries)
    described = ENGINE_DESCRIPTIONS.split('"')[1]
    assert run_query(raw_chain, described, **FAST).rows
    # A query of record-engine's that reads a view fails here, with the catalog's own error.
    lost = run_query(raw_chain, QUESTIONS[1].queries[0], **FAST)
    assert lost.error is not None and "step_flags" in lost.error


def test_the_file_questions_show_every_attempt(raw_chain: Path) -> None:
    files, diffs = RAW_QUESTIONS[2].queries
    with schema.connect_agent(raw_chain) as con:
        listed = con.execute(files).fetchall()
        shown = con.execute(diffs).fetchall()
        per_attempt = con.execute(
            "SELECT t.attempt_idx, count(DISTINCT d.path), count(*) FROM deltas d JOIN trials t "
            "USING (trial_id) WHERE d.hunk IS NOT NULL GROUP BY 1 ORDER BY 1"
        ).fetchall()
    assert {row[0] for row in listed} == {row[0] for row in shown} == {0, 1}
    # Paths first changed at one step tie; the path breaks the tie, so the list is one list.
    assert "ORDER BY min(d.step_idx), d.path)" in files and files.endswith(
        "min(d.step_idx), d.path"
    )
    for attempt_idx, paths, changes in per_attempt:
        assert sum(row[0] == attempt_idx for row in listed) == min(paths, RAW_PATHS_PER_ATTEMPT)
        assert sum(row[0] == attempt_idx for row in shown) == min(changes, RAW_DIFFS_PER_ATTEMPT)


def test_the_last_change_question_answers_for_an_attempt_that_changed_nothing() -> None:
    (sql,) = RAW_QUESTIONS[1].queries
    con = duckdb.connect()
    con.execute("CREATE TABLE trials (trial_id INT, attempt_idx INT)")
    con.execute(
        "CREATE TABLE steps (trial_id INT, step_idx INT, tool VARCHAR, command_shell VARCHAR, "
        "args_json VARCHAR, output VARCHAR)"
    )
    con.execute("CREATE TABLE deltas (trial_id INT, step_idx INT)")
    con.execute("INSERT INTO trials VALUES (1, 0), (2, 1)")
    con.execute(
        "INSERT INTO steps VALUES (1, 1, 'Bash', 'ls', '{}', ''), (1, 2, 'Bash', 'cat', '{}', ''), "
        "(2, 1, 'Bash', 'pwd', '{}', '')"
    )
    con.execute("INSERT INTO deltas VALUES (1, 2)")
    assert [(row[0], row[1]) for row in con.execute(sql).fetchall()] == [(0, 2), (1, 1)]


# -- the loop ---------------------------------------------------------------------------------


def test_a_raw_chain_runs_to_its_budget_beside_record_engine(tmp_path: Path) -> None:
    corpus = make_corpus(tmp_path)
    found = make_settings(corpus, ("control", "record-engine", RAW))
    assert found.arm_derived == {RAW: NO_VIEWS_DERIVED} and found.query is not None
    assert {f"{RAW}/1", f"{RAW}/2"} <= set(found.prefix_sha256)
    harbor = FakeHarbor()
    runner = make_runner(corpus, tmp_path, harbor, settings=found)
    run_until_done(runner)
    for arm, views in (("record-engine", VIEW_NAMES), (RAW, set())):
        attempts = chains.read_attempts(chain_of(runner, arm))
        assert [(a.attempt_idx, a.outcome) for a in attempts] == [(1, "failed"), (2, "failed")]
        assert [(a.queries, a.query_tool_ready) for a in attempts] == [(0, True), (0, True)]
        assert all(a.prompt_delivered and a.preregistration == COMMIT for a in attempts)
        ingests = chains.read_ingests(chain_of(runner, arm))
        assert [(i.attempt_idx, i.ok) for i in ingests] == [(1, True)], ingests
        store = chains.store_dir(chain_of(runner, arm))
        assert chains.store_trials(store) == (TRIAL_ID, attempts[0].trial_id)
        assert views_in(store) == views
    note = {name: config["agents"][0]["kwargs"]["repair_note"] for name, config in harbor.launched}
    stem = "t-exp2-hello-world__K3GBok3"
    assert note[f"{stem}-{RAW}-a2"] == prefix(RAW, 2)  # type: ignore[arg-type]
    assert note[f"{stem}-record-engine-a2"] == prefix("record-engine", 2)


def test_raw_alone_needs_the_label_an_engine_arm_runs_under(tmp_path: Path) -> None:
    corpus = make_corpus(tmp_path)
    alone = make_settings(corpus, (RAW,))
    assert alone.query is not None and alone.query.arm == RAW
    with pytest.raises(chains.ChainError, match="committed preregistration"):
        make_runner(corpus, tmp_path, FakeHarbor(), preregistration=None, settings=alone)


# -- record-engine-bare, the record-only arm --------------------------------------------------


def test_the_bare_arm_is_the_raw_arm_but_for_its_prompt() -> None:
    bare, raw = arm_config(BARE), arm_config(RAW)  # type: ignore[arg-type]
    assert BARE in RECORD_ARMS and BARE in ENGINE_ARMS and BARE in NO_VIEWS_ARMS
    assert bare.model_dump(exclude={"arm"}) == raw.model_dump(exclude={"arm"})
    assert prefix(BARE, 2) != prefix(RAW, 2)  # type: ignore[arg-type]


def test_the_bare_prompt_says_what_the_record_is_and_gives_no_ready_query() -> None:
    text = record_text(BARE)  # type: ignore[arg-type]
    assert text == "\n\n".join(
        [
            RECORD_INTRO,
            ENGINE_ACCESS,
            BARE_STEPS,
            CLAIMS,
            f"{RAW_TABLE_GUIDE}\n{ENGINE_DESCRIPTIONS}",
        ]
    )
    assert prefix(BARE, 3) == "\n\n".join([note(3), text])  # type: ignore[arg-type]
    assert "question" not in text.lower() and QUESTIONS_HEADER not in text
    assert not any(name in text for name in VIEW_NAMES)
    # The query command appears twice: how to call it, and how to read the descriptions.
    assert text.count(QUERY_COMMAND) == 2
    for question in (*QUESTIONS, *RAW_QUESTIONS):
        assert not any(sql in text for sql in question.queries)


def test_the_bare_steps_are_the_record_steps_without_their_pointers_to_questions() -> None:
    restored = BARE_STEPS
    for old, new in BARE_STEP_EDITS:
        assert RECORD_STEPS.count(old) == 1 and BARE_STEPS.count(new) == 1
        restored = restored.replace(new, old)
    assert restored == RECORD_STEPS
    assert BARE_STEPS.splitlines()[0] == "Work in this order:"
    assert [line[:2] for line in BARE_STEPS.splitlines()[1:]] == ["1.", "2.", "3.", "4."]
    with pytest.raises(PromptError, match="no longer holds"):
        bare_steps(RECORD_STEPS.replace("(question 2)", "(question two)"))
    with pytest.raises(PromptError, match="points to a question"):
        bare_steps(RECORD_STEPS + " See question 5.")


def test_what_the_bare_prompt_names_is_in_a_store_without_views(raw_chain: Path) -> None:
    described = ENGINE_DESCRIPTIONS.split('"')[1]
    outcome = run_query(raw_chain, described, **FAST)
    assert outcome.error is None and outcome.rows
    tables = run_query(
        raw_chain, "SELECT table_name, comment FROM duckdb_tables() WHERE NOT internal", **FAST
    )
    assert tables.error is None and len(tables.rows) == len(relations(views=False))
    assert run_query(
        raw_chain, "SELECT count(*) AS n FROM duckdb_views() WHERE NOT internal", **FAST
    ).rows == ['{"n":0}']


def test_a_bare_chain_runs_to_its_budget(tmp_path: Path) -> None:
    corpus = make_corpus(tmp_path)
    found = make_settings(corpus, (BARE,))
    assert found.arm_derived == {BARE: NO_VIEWS_DERIVED}
    assert found.query is not None and found.query.arm == BARE
    harbor = FakeHarbor()
    runner = make_runner(corpus, tmp_path, harbor, settings=found)
    run_until_done(runner)
    attempts = chains.read_attempts(chain_of(runner, BARE))
    assert [(a.attempt_idx, a.outcome) for a in attempts] == [(1, "failed"), (2, "failed")]
    assert [(a.queries, a.query_tool_ready, a.prompt_delivered) for a in attempts] == [
        (0, True, True),
        (0, True, True),
    ]
    assert [(i.attempt_idx, i.ok) for i in chains.read_ingests(chain_of(runner, BARE))] == [
        (1, True)
    ]
    store = chains.store_dir(chain_of(runner, BARE))
    assert chains.store_trials(store) == (TRIAL_ID, attempts[0].trial_id)
    assert views_in(store) == set()
    note_of = {name: c["agents"][0]["kwargs"]["repair_note"] for name, c in harbor.launched}
    assert note_of[f"t-exp2-hello-world__K3GBok3-{BARE}-a2"] == prefix(BARE, 2)  # type: ignore[arg-type]
