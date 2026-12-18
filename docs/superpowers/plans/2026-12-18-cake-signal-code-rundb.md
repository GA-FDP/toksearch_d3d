# CakeSignal on code_rundb Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `CakeSignal(expr, "eq"|"prof", tag=..., run=...)` reads the right CAKE run's tree from the per-shot versioned store, choosing the run from the published `code_rundb` snapshot instead of the hand-copied `iri_logs.db`.

**Architecture:** Two repos. **Part A (toksearch):** `MdsSignal.gather` gains `tree_shot=`. The store version and per-shot path are resolved by the real shot, while the tree opens at `tree_shot` and the shared shard follows it. **Part B (toksearch_d3d):** a pure lookup module `_cake_runs.py` loads `IRI_RUN_LOG`, `IRI_UPLOAD_LOG` and the deleted rows of `PLASMAS` once per process per snapshot pin. `CakeSignal` picks a run (latest eligible, or an explicit `run={shot: IRI_ID}`) and calls `MdsSignal.gather(shot, ..., tree_shot=upload_id)`. `iri_logs.db` and its download cache are removed.

**Spec:** `docs/superpowers/specs/2026-12-18-cake-signal-code-rundb-design.md` (this repo, branch `cake-signal`). Decided at review: default tag `CAKE_FDP`; eligibility is per tree.

**Tech Stack:** Python, unittest, DuckDB (test fixture), MDSplus, toksearch, pixi.

**Order and gates:**
- Part A first. Its release (Task A5) and Part B's live tests (Task B5) need the user's go-ahead.
- Part B's branch `cake-signal` is stacked on `code-rundb` (toksearch_d3d PR #80), which is held until toksearch 2.26.0 is blessed. Merge PR #80 first, then this.
- One fdp-core bless at the end carries toksearch 2.27.0 (contains 2.26.0) and toksearch_d3d (C1c + this). The bless is on hold: don't start it without the user.

---

## File map

**toksearch** (`/fusion/projects/dt/sammuli/fdp_dev/repos/toksearch`)
- Modify `toksearch/signal/mds.py`: `_resolve_store_path(..., tree_number=None)`, `MdsLocalSignal.gather/_store_path`, `MdsTreeRegistry.open_tree(owner_shot=)/close_tree`, `MdsRemoteSignal.gather/_do_gather/_store_path`, `MdsSignal.gather`.
- Modify `tests/test_mds_versioning.py`: four new test classes.

**toksearch_d3d** (`/fusion/projects/dt/sammuli/fdp_dev/repos/toksearch_d3d/.worktrees/cake-signal`)
- Create `toksearch_d3d/signal/_cake_runs.py`: `CakeRun`, `CakeRuns`, `NoCakeRun`, `load()`, `runs()`.
- Rewrite `toksearch_d3d/signal/cake.py`: `CakeSignal`, `CakeRunWarning`, `CakeRunNotInVersion`.
- Create `tests/cake_fixture.py`: an in-memory DuckDB `code_rundb`.
- Create `tests/test_cake_runs.py`; rewrite `tests/test_cake_signal.py`; rewrite `TestCakeSignalSpec` in `tests/test_signal_spec.py`.
- Create `tests/test_cake_signal_live.py`.
- Delete `toksearch_d3d/signal/_cake_cache.py`, `tests/test_cake_cache.py`.
- Modify `toksearch_d3d/data/d3d.yaml` (drop `CAKE_DB_PATH`), `recipe/recipe.yaml` and `pixi.toml` (drop `filelock`, `pelicanplatform`; floor toksearch), `toksearch_d3d/__init__.py` (docstrings, exports), `CLAUDE.md`, `toksearch_d3d/skills/d3d-efit/SKILL.md`.

---

# Part A: toksearch `tree_shot`

Setup (main's `pixi.lock` is stale; if `pixi install` fails on 404s, run `pixi update` and leave the lock out of the commits unless the user asks):

```bash
cd /fusion/projects/dt/sammuli/fdp_dev/repos/toksearch
git fetch origin
git worktree add .worktrees/cake-tree-shot -b cake-tree-shot origin/main
cd .worktrees/cake-tree-shot && pixi install && pixi run build
```

Tests run with `pixi run python -m pytest -q tests/<file>`. Do not run the whole suite (`pixi run test`): its multiprocessing and Ray tests hang here. The gate is `tests/test_mds_versioning.py tests/test_mds.py tests/test_store_path.py tests/test_store_catalog.py`.

## Task A1: `_resolve_store_path` takes a tree number

**Files:** Modify `toksearch/signal/mds.py` (`_resolve_store_path`). Test `tests/test_mds_versioning.py`.

- [ ] **Step 1: Write the failing test.** Append before the `if __name__` block (or at the end if there is none):

```python
class TestTreeNumberSplitsVersionFromFile(unittest.TestCase):
    """A CAKE tree is named by its upload id but versioned by its shot."""

    def setUp(self):
        self.index = FakeIndex(shots={204352: 3},
                               shards={"efit-20": 2, "efit-0": 5})
        p = mock.patch.object(mds_module, "_store_index",
                              return_value=self.index)
        p.start()
        self.addCleanup(p.stop)

    def resolve(self, **kw):
        return mds_module._resolve_store_path(
            "efit", 204352, None, None, "root", "/views", "", "test", **kw)

    def test_version_and_shot_path_follow_the_shot(self):
        version, path = self.resolve(tree_number=20435207)
        self.assertEqual(version, 3)
        self.assertIn("/shots/2043/204352/v3/", path)
        self.assertEqual(
            [c[1] for c in self.index.calls if c[0] == "shot"], [204352])

    def test_the_shard_follows_the_tree_number(self):
        _, path = self.resolve(tree_number=20435207)
        self.assertIn("/shared/efit-20/v2/", path)
        self.assertNotIn("/shared/efit-0/", path)

    def test_without_a_tree_number_the_shard_follows_the_shot(self):
        _, path = self.resolve()
        self.assertIn("/shared/efit-0/v5/", path)
```

- [ ] **Step 2: Run it.** `pixi run python -m pytest -q tests/test_mds_versioning.py -k TreeNumber`. Expected: 2 FAIL (`unexpected keyword argument 'tree_number'`), 1 pass.

- [ ] **Step 3: Implement.** Change the signature and the shard line:

```python
def _resolve_store_path(treename, shot, version, snapshot, catalog_root,
                        views_root, fallback, subject, tree_number=None):
```

Add to the end of the docstring:

```
    ``tree_number`` is the number the tree file carries, when that is not the
    shot: a CAKE tree is ``efit_<upload id>`` under its real shot. The version
    and the per-shot path follow ``shot``; the shared shard follows the file's
    own number, which is where an upload with no shot was filed.
```

Replace `shard = shard_key(treename, shot)` with:

```python
    shard = shard_key(treename, shot if tree_number is None else tree_number)
```

- [ ] **Step 4: Run it.** Same command. Expected: 3 pass. Then the gate files: all pass.

- [ ] **Step 5: Commit.**

```bash
git add toksearch/signal/mds.py tests/test_mds_versioning.py
git commit -m "$(cat <<'EOF'
mds: _resolve_store_path takes the tree file's number for the shard

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

## Task A2: `MdsLocalSignal.gather(tree_shot=)`

**Files:** Modify `toksearch/signal/mds.py` (`MdsLocalSignal`). Test `tests/test_mds_versioning.py`.

- [ ] **Step 1: Write the failing tests.**

```python
class TestLocalTreeShot(LocalPinTest):
    def test_the_tree_opens_at_tree_shot_and_resolves_by_shot(self):
        with self.assertRaises(Exception):
            self.signal().gather(165920, version=2, tree_shot=16592007)
        self.assertEqual(self.seen[-1]["shot"], 16592007)
        self.assertEqual(self.seen[-1]["version"], 2)
        self.assertIn("/165920/v2/", self.path())
        self.assertEqual(
            [c[1] for c in self.index.calls if c[0] == "shot"], [165920])

    def test_without_tree_shot_nothing_changes(self):
        self.gather(version=2)
        self.assertEqual(self.seen[-1]["shot"], 165920)

    def test_cleanup_closes_every_number_opened_for_the_shot(self):
        # Three signals on one treename: two CAKE uploads and the plain shot.
        sigs = [(self.signal(), 16592007), (self.signal(), 16592009),
                (self.signal(), None)]
        trees = self._gather_with_fake_trees(sigs)
        MdsTreeRegistry().close_tree("bci", 165920)
        for tree in trees.values():
            tree.close.assert_called_once()
        self.assertNotIn(("bci", 165920), MdsTreeRegistry()._owned)
```

(`_gather_with_fake_trees` gathers each signal with a fake tree per number and
returns `{number: tree}`.)

- [ ] **Step 2: Run them.** `-k LocalTreeShot`. Expected: 2 FAIL, 1 pass (the unchanged-behaviour test).

- [ ] **Step 3: Implement.** In `MdsLocalSignal`:

```python
    def gather(self, shot, version=None, snapshot=None, tree_shot=None):
```

Add to its docstring's Arguments:

```
            tree_shot (int): Open the tree at this number instead of
                ``shot``. The store version is still resolved by ``shot``.
```

Replace the start of the body, down to and including the `open_tree` call, with:

```python
        results = {}

        number = shot if tree_shot is None else tree_shot
        resolved, store_path = self._store_path(shot, version, snapshot,
                                                tree_number=number)
        treepath = (MdsTreePath(**{self.treename: store_path})
                    if store_path else self.treepath)

        tree = MdsTreeRegistry().open_tree(
            self.treename, number, treepath=treepath, version=resolved,
            owner_shot=shot)
```

`_store_path`:

```python
    def _store_path(self, shot, version, snapshot, tree_number=None):
        ...
        return _resolve_store_path(
            self.treename, shot, version, snapshot,
            root, (root + "/views") if root else "",
            os.environ.get("default_tree_path", ""),
            "this environment", tree_number=tree_number)
```

`MdsTreeRegistry` keeps the bookkeeping, not the signal. `open_tree` gains
`owner_shot=None`; when it differs from the number opened, the number is
recorded in `self._owned[(treename, owner_shot)]` (reset on construction,
`close_all_trees` and pickling). `close_tree(treename, shot)` with no version
closes `shot` and every number recorded for it, then drops the record.
`MdsLocalSignal.cleanup_shot` is unchanged: `close_tree(self.treename, shot)`.

Why in the registry: `SignalRegistry.cleanup_shot` calls `cleanup_shot` once
per treename (`cleanup_shot_key`), on one of the signals. Per-signal state
(an earlier draft kept `_shot_state[shot] = number` on the signal) leaked a
tree whenever two signals on one treename opened different numbers for a shot.

Until Task B4 floors toksearch at 2.27.0, toksearch_d3d's B2 unit tests
autospec `MdsSignal.gather` against a stub, `_gather_2_27`, with the
`tree_shot=` signature, so they run against an installed toksearch without it.

- [ ] **Step 4: Run.** `-k LocalTreeShot`: 3 pass. Gate files: all pass.

- [ ] **Step 5: Commit** (`mds: MdsLocalSignal.gather(tree_shot=) opens a tree at a number other than its shot`).

## Task A3: `MdsRemoteSignal.gather(tree_shot=)`

**Files:** Modify `toksearch/signal/mds.py` (`MdsRemoteSignal`). Test `tests/test_mds_versioning.py`.

- [ ] **Step 1: Write the failing tests.**

```python
class TestRemoteTreeShot(PinTest):
    def test_the_tree_opens_at_tree_shot_and_resolves_by_shot(self):
        with self.assertRaises(Exception):
            self.signal().gather(165920, version=2, tree_shot=16592007)
        self.assertEqual(self.seen[-1]["shot"], 16592007)
        self.assertEqual(self.seen[-1]["version"], 2)
        self.assertIn("/165920/v2/", self.seen[-1]["tree_path"])

    def test_without_tree_shot_nothing_changes(self):
        self.gather(version=2)
        self.assertEqual(self.seen[-1]["shot"], 165920)

    def test_the_retry_keeps_tree_shot(self):
        calls = {"n": 0}

        def fail_once_then_capture(server, treename, shot, version=None,
                                   tree_path=None):
            calls["n"] += 1
            if calls["n"] == 1:
                raise self.mds.MDSplusERROR("%MDSPLUS-E-ERROR, Error")
            self.seen.append(dict(shot=shot, version=version))
            raise RuntimeError("stop")

        self._open.stop()
        with mock.patch.object(MdsConnectionRegistry, "open_tree",
                               side_effect=fail_once_then_capture):
            with mock.patch.object(MdsConnectionRegistry, "disconnect"):
                self.registry._connection_map["fdp://host/mdsip"] = self.conn
                with self.assertRaises(Exception):
                    self.signal().gather(165920, version=2,
                                         tree_shot=16592007)
        self._open.start()
        self.assertEqual(calls["n"], 2)
        self.assertEqual(self.seen[-1], dict(shot=16592007, version=2))
```

- [ ] **Step 2: Run them.** `-k RemoteTreeShot`. Expected: 2 FAIL, 1 pass.

- [ ] **Step 3: Implement.** In `MdsRemoteSignal`:
  - `def gather(self, shot, version=None, snapshot=None, tree_shot=None):` with the same docstring line as Task A2. Both `self._do_gather(...)` calls (first try and the retry) pass `tree_shot=tree_shot`.
  - `_do_gather`:

```python
    def _do_gather(self, shot, version=None, snapshot=None, tree_shot=None):
        registry = MdsConnectionRegistry()
        number = shot if tree_shot is None else tree_shot
        resolved, tree_path = self._store_path(registry, shot, version,
                                               snapshot, tree_number=number)
        connection = registry.open_tree(
            self.server, self.treename, number,
            version=resolved, tree_path=tree_path)
```

  (the rest unchanged). `cleanup_shot` stays a no-op: remote trees are not per-shot resources.
  - `_store_path(self, registry, shot, version, snapshot, tree_number=None)` passes `tree_number=tree_number` to `_resolve_store_path`.

- [ ] **Step 4: Run.** `-k RemoteTreeShot`: 3 pass. Gate files: all pass.

- [ ] **Step 5: Commit** (`mds: MdsRemoteSignal.gather(tree_shot=), kept across the MDSplusERROR retry`).

## Task A4: `MdsSignal.gather` forwards `tree_shot`

**Files:** Modify `toksearch/signal/mds.py` (`MdsSignal.gather`). Test `tests/test_mds_versioning.py`.

- [ ] **Step 1: Write the failing test.**

```python
class TestMdsSignalForwardsTreeShot(unittest.TestCase):
    def test_forwarded(self):
        from toksearch.signal.mds import MdsSignal
        sig = MdsSignal(r"\bci::top", "bci", location="/some/path")
        with mock.patch.object(sig.sig, "gather", return_value={}) as g:
            sig.gather(165920, version=2, snapshot="s", tree_shot=16592007)
        g.assert_called_once_with(165920, version=2, snapshot="s",
                                  tree_shot=16592007)

    def test_omitted_is_none(self):
        from toksearch.signal.mds import MdsSignal
        sig = MdsSignal(r"\bci::top", "bci", location="/some/path")
        with mock.patch.object(sig.sig, "gather", return_value={}) as g:
            sig.gather(165920)
        g.assert_called_once_with(165920, version=None, snapshot=None,
                                  tree_shot=None)
```

- [ ] **Step 2: Run.** `-k ForwardsTreeShot`: 2 FAIL.

- [ ] **Step 3: Implement.**

```python
    def gather(self, shot, version=None, snapshot=None, tree_shot=None):
        ...
        return self.sig.gather(shot, version=version, snapshot=snapshot,
                               tree_shot=tree_shot)
```

with the `tree_shot` docstring line from Task A2. Search for other `Signal` subclasses that wrap an `MdsSignal`'s `sig.gather` (`git grep -n "sig.gather(" toksearch`) and forward it there too.

- [ ] **Step 4: Run** the gate files: all pass.

- [ ] **Step 5: Commit** (`mds: MdsSignal.gather forwards tree_shot`).

## Task A5: PR and staging release (ask the user first)

1. Push `cake-tree-shot`, open a PR titled `mds: gather(tree_shot=) opens a tree at a number other than its shot`. The body explains the CAKE case (`efit_<upload id>` stored under its real shot) and that omitting `tree_shot` changes nothing.
2. When CI is green and the user says so: merge with `gh pr merge <n> --rebase`. Then follow the `fdp-release` skill to tag `staging-2.27.0` from updated `main` and verify the files on `ga-fdp/label/staging`. Do not cut `release-*`.

---

# Part B: toksearch_d3d CakeSignal

Work in `/fusion/projects/dt/sammuli/fdp_dev/repos/toksearch_d3d/.worktrees/cake-signal` (branch `cake-signal`, on top of `code-rundb`). `pixi install` if `.pixi` is missing. This env has no pytest: run tests with `pixi run python -m unittest tests.<module>`, and the full suite with `pixi run fdp run python -m unittest discover -s tests -p "test_*.py"` (164 tests passed at C1c).

## Task B1: The lookup, `_cake_runs.py`

**Files:** Create `toksearch_d3d/signal/_cake_runs.py`, `tests/cake_fixture.py`, `tests/test_cake_runs.py`.

- [ ] **Step 1: The fixture.** `tests/cake_fixture.py`:

```python
"""An in-memory code_rundb with the three tables CakeSignal reads.

Column names and types follow the published snapshot: IGNORE is BOOLEAN,
PLASMAS.deleted is a small integer. Queries use code_rundb.dbo.X, so the
tables live in an attached database named code_rundb, schema dbo.
"""
from datetime import datetime

import duckdb


def build(runs, uploads, deleted=()):
    """runs: (iri_id, shot, tag, ignore); uploads: (iri_id, tree, upload_id,
    ignore); deleted: (tree, upload_id)."""
    con = duckdb.connect()
    con.execute("ATTACH ':memory:' AS code_rundb")
    con.execute("CREATE SCHEMA code_rundb.dbo")
    con.execute('CREATE TABLE code_rundb.dbo.IRI_RUN_LOG (IRI_ID BIGINT, '
                'SHOT INTEGER, TAG VARCHAR, RUN_DATE TIMESTAMP, "IGNORE" BOOLEAN)')
    con.execute('CREATE TABLE code_rundb.dbo.IRI_UPLOAD_LOG (ID INTEGER, '
                'IRI_ID BIGINT, UPLOAD_TREE VARCHAR, UPLOAD_ID BIGINT, '
                '"IGNORE" BOOLEAN)')
    con.execute("CREATE TABLE code_rundb.dbo.PLASMAS (tree VARCHAR, "
                "run_id BIGINT, deleted UTINYINT)")
    for iri, shot, tag, ignore in runs:
        con.execute("INSERT INTO code_rundb.dbo.IRI_RUN_LOG VALUES (?,?,?,?,?)",
                    [iri, shot, tag, datetime(2026, 1, 1), ignore])
    for i, (iri, tree, uid, ignore) in enumerate(uploads):
        con.execute("INSERT INTO code_rundb.dbo.IRI_UPLOAD_LOG VALUES (?,?,?,?,?)",
                    [i, iri, tree, uid, ignore])
    for tree, uid in deleted:
        con.execute("INSERT INTO code_rundb.dbo.PLASMAS VALUES (?,?,1)",
                    [tree, uid])
    return con


def both(iri, shot, nn, ignore=False):
    """A run's two uploads, numbered the way CAKE numbers them."""
    return [(iri, "EFIT", shot * 100 + nn, ignore),
            (iri, "OMFIT_PROFS", shot * 1000 + nn, ignore)]


def shot_204352():
    """Five runs, as in code_rundb on 2026-12-18."""
    runs = [(2043520002, 204352, "IRI_CAKE01", False),
            (2043520003, 204352, "CAKE_FDP", False),
            (2043520004, 204352, "CAKE_FDP_ida_lite", False),
            (2043520005, 204352, "CAKE_FDP_ida_lite", False),
            (2043520006, 204352, "CAKE_FDP_ida_lite", False)]
    uploads = (both(2043520002, 204352, 1) + both(2043520003, 204352, 2)
               + [(2043520004, "EFIT", 20435205, False),
                  (2043520004, "OMFIT_PROFS", 204352003, False),
                  (2043520005, "EFIT", 20435206, False),
                  (2043520005, "OMFIT_PROFS", 204352004, False),
                  (2043520006, "EFIT", 20435207, False),
                  (2043520006, "OMFIT_PROFS", 204352005, False)])
    return runs, uploads
```

- [ ] **Step 2: Write the failing tests.** `tests/test_cake_runs.py`:

```python
import unittest
from unittest import mock

from tests import cake_fixture as fx
from toksearch_d3d.signal import _cake_runs
from toksearch_d3d.signal._cake_runs import NoCakeRun, load


def catalogue(runs, uploads, deleted=()):
    return load(fx.build(runs, uploads, deleted))


class TestLatest(unittest.TestCase):
    def test_the_highest_iri_id_of_the_tag(self):
        c = catalogue(*fx.shot_204352())
        run = c.latest(204352, "CAKE_FDP_ida_lite", "efit")
        self.assertEqual((run.iri_id, run.efit, run.omfit_profs),
                         (2043520006, 20435207, 204352005))

    def test_other_tags_are_not_considered(self):
        c = catalogue(*fx.shot_204352())
        self.assertEqual(c.latest(204352, "CAKE_FDP", "efit").iri_id,
                         2043520003)

    def test_an_ignored_run_is_skipped(self):
        runs, uploads = fx.shot_204352()
        runs[-1] = (2043520006, 204352, "CAKE_FDP_ida_lite", True)
        c = catalogue(runs, uploads)
        self.assertEqual(c.latest(204352, "CAKE_FDP_ida_lite", "efit").iri_id,
                         2043520005)

    def test_an_ignored_upload_skips_that_tree_only(self):
        runs, uploads = fx.shot_204352()
        uploads[-2] = (2043520006, "EFIT", 20435207, True)
        c = catalogue(runs, uploads)
        self.assertEqual(c.latest(204352, "CAKE_FDP_ida_lite", "efit").iri_id,
                         2043520005)
        self.assertEqual(
            c.latest(204352, "CAKE_FDP_ida_lite", "omfit_profs").iri_id,
            2043520006)

    def test_a_deleted_upload_skips_that_tree_only(self):
        runs, uploads = fx.shot_204352()
        c = catalogue(runs, uploads, deleted=[("OMFIT_PROFS", 204352005)])
        self.assertEqual(
            c.latest(204352, "CAKE_FDP_ida_lite", "omfit_profs").iri_id,
            2043520005)
        self.assertEqual(c.latest(204352, "CAKE_FDP_ida_lite", "efit").iri_id,
                         2043520006)

    def test_a_shared_upload_id_excludes_both_runs_for_that_tree(self):
        runs = [(2080490001, 208049, "IRI_CAKE01", False),
                (2080490002, 208049, "IRI_CAKE01", False)]
        uploads = [(2080490001, "EFIT", 20804901, False),
                   (2080490002, "EFIT", 20804901, False)]
        c = catalogue(runs, uploads)
        with self.assertRaises(NoCakeRun) as cm:
            c.latest(208049, "IRI_CAKE01", "efit")
        self.assertIn("shared upload id: efit", str(cm.exception))

    def test_a_run_without_the_tree_is_not_eligible_for_it(self):
        runs = [(1, 100, "T", False)]
        uploads = [(1, "EFIT", 10001, False)]
        c = catalogue(runs, uploads)
        self.assertEqual(c.latest(100, "T", "efit").iri_id, 1)
        with self.assertRaises(NoCakeRun) as cm:
            c.latest(100, "T", "omfit_profs")
        self.assertIn("no upload: omfit_profs", str(cm.exception))

    def test_padded_tags_match(self):
        c = catalogue([(1, 100, "CAKE_FDP   ", False)], fx.both(1, 100, 1))
        self.assertEqual(c.latest(100, "CAKE_FDP", "efit").iri_id, 1)


class TestNoCakeRun(unittest.TestCase):
    def test_unknown_shot(self):
        c = catalogue(*fx.shot_204352())
        with self.assertRaises(NoCakeRun) as cm:
            c.latest(1, "CAKE_FDP", "efit")
        self.assertIn("shot 1 has no CAKE runs", str(cm.exception))

    def test_unknown_tag_lists_the_shots_tags(self):
        c = catalogue(*fx.shot_204352())
        with self.assertRaises(NoCakeRun) as cm:
            c.latest(204352, "NOPE", "efit")
        msg = str(cm.exception)
        self.assertIn("CAKE_FDP_ida_lite", msg)
        self.assertIn("IRI_CAKE01", msg)

    def test_the_message_names_where_it_looked(self):
        c = catalogue(*fx.shot_204352())
        with self.assertRaises(NoCakeRun) as cm:
            c.latest(1, "CAKE_FDP", "efit")
        self.assertIn("the live code_rundb", str(cm.exception))

    def test_get_unknown(self):
        with self.assertRaises(NoCakeRun):
            catalogue(*fx.shot_204352()).get(42)


class TestForShotAndGet(unittest.TestCase):
    def test_for_shot_is_in_iri_id_order(self):
        c = catalogue(*fx.shot_204352())
        self.assertEqual([r.iri_id for r in c.for_shot(204352)],
                         [2043520002, 2043520003, 2043520004, 2043520005,
                          2043520006])

    def test_get(self):
        run = catalogue(*fx.shot_204352()).get(2043520004)
        self.assertEqual((run.shot, run.tag, run.efit), (204352,
                         "CAKE_FDP_ida_lite", 20435205))


class TestProcessCache(unittest.TestCase):
    def setUp(self):
        _cake_runs._CACHE.clear()
        self.addCleanup(_cake_runs._CACHE.clear)

    def test_one_connect_per_pin(self):
        built = fx.build(*fx.shot_204352())
        connect = mock.MagicMock()
        connect.return_value.__enter__.return_value = built
        with mock.patch.dict("os.environ",
                             {"FDP_SQL_SNAPSHOT_CODE_RUNDB": "code_rundb_A"}):
            a = _cake_runs.runs(connect)
            b = _cake_runs.runs(connect)
        self.assertIs(a, b)
        self.assertEqual(connect.call_count, 1)

    def test_a_different_pin_loads_again(self):
        connect = mock.MagicMock()
        connect.return_value.__enter__.side_effect = (
            lambda: fx.build(*fx.shot_204352()))
        with mock.patch.dict("os.environ",
                             {"FDP_SQL_SNAPSHOT_CODE_RUNDB": "code_rundb_A"}):
            _cake_runs.runs(connect)
        with mock.patch.dict("os.environ",
                             {"FDP_SQL_SNAPSHOT_CODE_RUNDB": "code_rundb_B"}):
            _cake_runs.runs(connect)
        self.assertEqual(connect.call_count, 2)


if __name__ == "__main__":
    unittest.main()
```

If `from tests import cake_fixture` fails because `tests/` is not a package here, check how other tests import helpers (`tests/pcssetup_synth.py` is one), and use the same form.

- [ ] **Step 3: Run them.** `pixi run python -m unittest tests.test_cake_runs`. Expected: ImportError (`_cake_runs`).

- [ ] **Step 4: Implement** `toksearch_d3d/signal/_cake_runs.py`:

```python
"""Which CAKE run a shot reads, from code_rundb.

A CAKE run is an IRI_RUN_LOG row; its trees are IRI_UPLOAD_LOG rows naming an
EFIT and an OMFIT_PROFS upload id, the number in the tree's file name. A shot
can have several runs of one tag (re-runs), so a reader has to choose one.
This module loads the three tables once and answers that question; it knows
nothing about MDSplus.
"""
import os
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

TREES = {"EFIT": "efit", "OMFIT_PROFS": "omfit_profs"}

_RUNS_SQL = ('SELECT IRI_ID, SHOT, TAG, RUN_DATE, "IGNORE" '
             "FROM code_rundb.dbo.IRI_RUN_LOG")
_UPLOADS_SQL = ('SELECT IRI_ID, UPLOAD_TREE, UPLOAD_ID, "IGNORE" '
                "FROM code_rundb.dbo.IRI_UPLOAD_LOG "
                "WHERE UPLOAD_TREE IN ('EFIT', 'OMFIT_PROFS')")
_DELETED_SQL = ("SELECT tree, run_id FROM code_rundb.dbo.PLASMAS "
                "WHERE tree IN ('EFIT', 'OMFIT_PROFS') AND deleted = 1")


class NoCakeRun(LookupError):
    """No run can be read for this shot, tag and tree."""


@dataclass(frozen=True)
class CakeRun:
    iri_id: int
    shot: int
    tag: str
    run_date: Optional[datetime]
    efit: Optional[int]
    omfit_profs: Optional[int]
    excluded: tuple = ()

    def upload_id(self, tree):
        """The upload id of ``tree`` ("efit" or "omfit_profs"), or None."""
        return getattr(self, tree)

    def eligible(self, tree):
        """Whether the latest-run rule may pick this run for ``tree``."""
        return not any(r == "ignored" or r.endswith(": " + tree)
                       for r in self.excluded)


class CakeRuns:
    def __init__(self, by_shot, snapshot=None):
        self._by_shot = by_shot
        self.snapshot = snapshot
        self._by_id = {r.iri_id: r for rs in by_shot.values() for r in rs}

    def _where(self):
        return self.snapshot or "the live code_rundb"

    def for_shot(self, shot):
        return list(self._by_shot.get(int(shot), []))

    def get(self, iri_id):
        try:
            return self._by_id[int(iri_id)]
        except KeyError:
            raise NoCakeRun("no CAKE run with IRI_ID {} in {}".format(
                iri_id, self._where())) from None

    def latest(self, shot, tag, tree):
        runs = self.for_shot(shot)
        if not runs:
            raise NoCakeRun("shot {} has no CAKE runs in {}".format(
                shot, self._where()))
        tagged = [r for r in runs if r.tag == tag]
        if not tagged:
            tags = sorted({r.tag for r in runs if r.tag})
            raise NoCakeRun(
                "shot {} has no CAKE run tagged {!r} in {}; its tags: {}".format(
                    shot, tag, self._where(), ", ".join(tags) or "none"))
        ok = [r for r in tagged if r.eligible(tree)]
        if not ok:
            raise NoCakeRun(
                "shot {} has {} {!r} run(s) in {}, none readable for {}: {}".format(
                    shot, len(tagged), tag, self._where(), tree,
                    "; ".join("{} ({})".format(r.iri_id, ", ".join(r.excluded))
                              for r in tagged)))
        return max(ok, key=lambda r: r.iri_id)


def _rows(conn, sql):
    cur = conn.cursor()
    try:
        cur.execute(sql)
        return cur.fetchall()
    finally:
        close = getattr(cur, "close", None)
        if close is not None:
            close()


def load(conn):
    """Read the three tables through a DB-API connection into CakeRuns."""
    uploads = {}   # iri_id -> {tree: (upload_id, ignored)}
    owners = {}    # (tree, upload_id) -> {iri_id}
    for iri, tree, uid, ignored in _rows(conn, _UPLOADS_SQL):
        tree, iri, uid = tree.strip().upper(), int(iri), int(uid)
        # No run has two uploads of one tree (checked 2026-12-18); if one
        # appears, the higher id is the later upload.
        prev = uploads.setdefault(iri, {}).get(tree)
        if prev is None or uid > prev[0]:
            uploads[iri][tree] = (uid, bool(ignored))
        owners.setdefault((tree, uid), set()).add(iri)
    deleted = {(t.strip().upper(), int(r)) for t, r in _rows(conn, _DELETED_SQL)}

    by_shot = {}
    for iri, shot, tag, run_date, ignored in _rows(conn, _RUNS_SQL):
        iri = int(iri)
        reasons = ["ignored"] if ignored else []
        ids = {}
        for tree, name in TREES.items():
            up = uploads.get(iri, {}).get(tree)
            if up is None:
                ids[name] = None
                reasons.append("no upload: " + name)
                continue
            uid, up_ignored = up
            ids[name] = uid
            if up_ignored:
                reasons.append("upload ignored: " + name)
            if (tree, uid) in deleted:
                reasons.append("deleted: " + name)
            if len(owners[(tree, uid)]) > 1:
                reasons.append("shared upload id: " + name)
        run = CakeRun(iri, int(shot), (tag or "").rstrip(), run_date,
                      ids["efit"], ids["omfit_profs"], tuple(reasons))
        by_shot.setdefault(run.shot, []).append(run)
    for rs in by_shot.values():
        rs.sort(key=lambda r: r.iri_id)
    return CakeRuns(by_shot, getattr(conn, "snapshot", None))


# One load per process per pin. toksearch settles FDP_SQL_SNAPSHOT_CODE_RUNDB
# before workers start, so every worker of a pipeline loads the same snapshot.
_CACHE = {}


def runs(connect=None):
    """The process's CakeRuns for the code_rundb snapshot in force."""
    from toksearch.sql.snapshot import env_var
    key = os.environ.get(env_var("code_rundb"), "")
    got = _CACHE.get(key)
    if got is None:
        if connect is None:
            from toksearch_d3d.sql import connect_code_rundb as connect
        with connect() as conn:
            got = load(conn)
        _CACHE[key] = got
    return got
```

- [ ] **Step 5: Run.** `pixi run python -m unittest tests.test_cake_runs`: all pass.

- [ ] **Step 6: Commit.**

```bash
git add toksearch_d3d/signal/_cake_runs.py tests/cake_fixture.py tests/test_cake_runs.py
git commit -m "$(cat <<'EOF'
cake: _cake_runs, the latest-run rule over code_rundb

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>
EOF
)"
```

## Task B2: `CakeSignal` on the lookup

**Files:** Rewrite `toksearch_d3d/signal/cake.py`, `tests/test_cake_signal.py`; rewrite `TestCakeSignalSpec` in `tests/test_signal_spec.py`.

- [ ] **Step 1: Write the failing tests.** Replace `tests/test_cake_signal.py` (its only test exercised the deleted SQLite download):

```python
import unittest
import warnings
from unittest import mock

from toksearch import MdsSignal

from tests import cake_fixture as fx
from toksearch_d3d.signal import _cake_runs
from toksearch_d3d.signal.cake import (
    CakeRunNotInVersion,
    CakeRunWarning,
    CakeSignal,
)
from toksearch_d3d.signal._cake_runs import NoCakeRun


class TreeFOPENR(Exception):
    """Stands in for MDSplus's exception, matched by class name."""


class CakeTest(unittest.TestCase):
    def setUp(self):
        runs, uploads = fx.shot_204352()
        runs.append((1473390001, 147339, "CAKE_FDP_ida_lite", False))
        uploads += fx.both(1473390001, 147339, 3)
        self.catalogue = _cake_runs.load(fx.build(runs, uploads))
        p = mock.patch.object(_cake_runs, "runs",
                              return_value=self.catalogue)
        p.start()
        self.addCleanup(p.stop)
        self.gathered = []
        g = mock.patch.object(MdsSignal, "gather", autospec=True,
                              side_effect=self.capture)
        g.start()
        self.addCleanup(g.stop)
        self.addCleanup(setattr, CakeSignal, "default_tag", "CAKE_FDP")

    def capture(self, sig, shot, version=None, snapshot=None, tree_shot=None):
        self.gathered.append(dict(shot=shot, version=version,
                                  snapshot=snapshot, tree_shot=tree_shot))
        return {"data": [1.0]}

    def sig(self, treename="eq", **kw):
        return CakeSignal(r"\ipmhd", treename, location="/x", **kw)


class TestChoosingTheRun(CakeTest):
    def test_latest_of_the_tag_opens_its_upload_under_the_shot(self):
        self.sig(tag="CAKE_FDP_ida_lite").gather(204352, version=3,
                                                 snapshot="cat_A")
        self.assertEqual(self.gathered[-1], dict(
            shot=204352, version=3, snapshot="cat_A", tree_shot=20435207))

    def test_prof_reads_the_omfit_profs_upload(self):
        self.sig("prof", tag="CAKE_FDP_ida_lite").gather(204352)
        self.assertEqual(self.gathered[-1]["tree_shot"], 204352005)

    def test_default_tag_is_cake_fdp(self):
        self.sig().gather(204352)
        self.assertEqual(self.gathered[-1]["tree_shot"], 20435202)

    def test_run_mapping_overrides_one_shot(self):
        s = self.sig(tag="CAKE_FDP_ida_lite", run={204352: 2043520004})
        s.gather(204352)
        s.gather(147339)
        self.assertEqual([g["tree_shot"] for g in self.gathered],
                         [20435205, 14733903])

    def test_a_named_run_of_another_shot_raises(self):
        with self.assertRaises(NoCakeRun):
            self.sig(run={147339: 2043520004}).gather(147339)

    def test_a_named_excluded_run_warns_and_is_read(self):
        runs, uploads = fx.shot_204352()
        runs[2] = (2043520004, 204352, "CAKE_FDP_ida_lite", True)
        self.catalogue = _cake_runs.load(fx.build(runs, uploads))
        _cake_runs.runs.return_value = self.catalogue
        with self.assertWarns(CakeRunWarning):
            self.sig(run={204352: 2043520004}).gather(204352)
        self.assertEqual(self.gathered[-1]["tree_shot"], 20435205)

    def test_no_run_raises_no_cake_run(self):
        with self.assertRaises(NoCakeRun):
            self.sig(tag="NOPE").gather(204352)


class TestDefaultTag(CakeTest):
    def test_frozen_at_construction(self):
        before = self.sig()
        CakeSignal.set_default_tag("CAKE_FDP_ida_lite")
        after = self.sig()
        self.assertEqual((before.tag, after.tag),
                         ("CAKE_FDP", "CAKE_FDP_ida_lite"))


class TestMissingTree(CakeTest):
    def test_absent_at_the_version_becomes_cake_run_not_in_version(self):
        MdsSignal.gather.side_effect = TreeFOPENR("%TREE-E-FOPENR")
        with self.assertRaises(CakeRunNotInVersion) as cm:
            self.sig(tag="CAKE_FDP_ida_lite").gather(204352, version=2)
        msg = str(cm.exception)
        self.assertIn("efit_20435207", msg)
        self.assertIn("2043520006", msg)
        self.assertIn("version=2", msg)
        self.assertIn("CakeSignal.runs(204352)", msg)

    def test_other_errors_pass_through(self):
        MdsSignal.gather.side_effect = KeyError("x")
        with self.assertRaises(KeyError):
            self.sig().gather(204352)


class TestConstruction(CakeTest):
    def test_bad_treename(self):
        with self.assertRaises(ValueError):
            self.sig("nope")

    def test_cake_db_location_is_gone(self):
        with self.assertRaises(TypeError) as cm:
            self.sig(cake_db_location="/x.db")
        self.assertIn("tag=", str(cm.exception))

    def test_run_must_be_a_mapping(self):
        with self.assertRaises(TypeError):
            self.sig(run=2043520004)


class TestRuns(CakeTest):
    def test_columns_and_latest_flags(self):
        df = CakeSignal.runs(204352)
        self.assertEqual(list(df.columns), [
            "iri_id", "tag", "run_date", "efit", "omfit_profs", "excluded",
            "latest_efit", "latest_omfit_profs"])
        latest = df[df.latest_efit].set_index("tag").iri_id.to_dict()
        self.assertEqual(latest["CAKE_FDP_ida_lite"], 2043520006)
        self.assertEqual(latest["CAKE_FDP"], 2043520003)

    def test_tag_filter(self):
        self.assertEqual(len(CakeSignal.runs(204352, tag="CAKE_FDP_ida_lite")), 3)


if __name__ == "__main__":
    unittest.main()
```

In `tests/test_signal_spec.py`, replace `TestCakeSignalSpec` (whole class) with:

```python
class TestCakeSignalSpec(unittest.TestCase):
    """CakeSignal's identity: the tree, the tag and any named runs."""

    def _signal(self, expression=r"\ipmhd", treename="eq", **kwargs):
        from toksearch_d3d import CakeSignal
        return CakeSignal(expression, treename, location="/x", **kwargs)

    def tearDown(self):
        from toksearch_d3d import CakeSignal
        CakeSignal.default_tag = "CAKE_FDP"

    def test_declares_its_fields(self):
        self.assertNotIn("spec_incomplete", self._signal().spec())

    def test_inherits_mds_fields(self):
        fields = self._signal().spec()["fields"]
        self.assertEqual(fields["expression"], r"\ipmhd")
        self.assertEqual(fields["treename"], "efit")

    def test_records_tag_and_run(self):
        fields = self._signal(tag="T", run={204352: 2043520004}).spec()["fields"]
        self.assertEqual(fields["tag"], "T")
        self.assertEqual(fields["run"], {"204352": 2043520004})

    def test_the_default_tag_is_recorded_not_left_implicit(self):
        self.assertEqual(self._signal().spec()["fields"]["tag"], "CAKE_FDP")

    def test_different_trees_tags_and_runs_differ(self):
        base = self._signal().spec()
        self.assertNotEqual(base, self._signal(treename="prof").spec())
        self.assertNotEqual(base, self._signal(tag="T").spec())
        self.assertNotEqual(base, self._signal(run={1: 10001}).spec())

    def test_identical_signals_have_equal_specs(self):
        self.assertEqual(self._signal().spec(), self._signal().spec())

    def test_spec_is_canonically_serializable(self):
        canonical_json(self._signal(run={1: 10001}).spec())
```

- [ ] **Step 2: Run them.** `pixi run python -m unittest tests.test_cake_signal tests.test_signal_spec`. Expected: ImportError on `CakeRunNotInVersion`.

- [ ] **Step 3: Implement.** Replace `toksearch_d3d/signal/cake.py`:

```python
"""CakeSignal: CAKE equilibria and profiles, the run chosen through code_rundb.

A CAKE tree is a file named by its upload id (efit_<id>, omfit_profs_<id>),
stored in the versioned store under the real shot. CakeSignal picks the run
from the published code_rundb snapshot, then has MdsSignal resolve the store
version by the shot and open the tree at the upload id.
"""
import warnings
from collections.abc import Mapping
from typing import Iterable, Optional, Union

from toksearch import MdsSignal, MdsTreePath

from toksearch_d3d.signal import _cake_runs
from toksearch_d3d.signal._cake_runs import NoCakeRun

_TREES = {"eq": "efit", "efit": "efit",
          "prof": "omfit_profs", "omfit_profs": "omfit_profs"}

# MDSplus's errors for a tree file that is not on the search path. Matched by
# name: the local and remote transports raise them from different modules.
_MISSING_TREE = {"TreeFOPENR", "TreeFILE_NOT_FOUND"}

_REMOVED = object()


class CakeRunWarning(UserWarning):
    """A run named in run= is one the latest-run rule would have skipped."""


class CakeRunNotInVersion(LookupError):
    """The chosen run's tree is not in the store version being read."""


class CakeSignal(MdsSignal):
    #: The tag used when tag= is not given. Change it with set_default_tag().
    default_tag = "CAKE_FDP"

    def __init__(
        self,
        expression: str,
        treename: str,
        location: Optional[Union[str, MdsTreePath]] = None,
        dims: Iterable[str] = ("times",),
        data_order: Optional[Iterable[str]] = None,
        fetch_units: bool = True,
        *,
        tag: Optional[str] = None,
        run: Optional[Mapping] = None,
        cake_db_location=_REMOVED,
    ):
        """Fetch CAKE data (EFIT equilibria or OMFIT profiles) from MDSplus.

        Arguments:
            expression: The TDI expression to fetch.
            treename: "eq" (or "efit") for equilibria, "prof" (or
                "omfit_profs") for profiles.
            location: As for MdsSignal.
            dims, data_order, fetch_units: As for MdsSignal.
            tag: The CAKE tag whose runs to read, e.g. "CAKE_FDP_ida_lite".
                Defaults to CakeSignal.default_tag at construction time.
            run: {shot: IRI_ID} for shots that should read a specific run
                rather than the latest. CakeSignal.runs(shot) lists a shot's
                runs. A named run is read even when the latest-run rule would
                skip it, with a CakeRunWarning.

        Which run: by default the highest IRI_ID of the tag whose tree is not
        ignored, deleted, or shared with another run's upload. A shot with no
        such run raises NoCakeRun, naming the tags it does have. If the run's
        tree is not in the store version being read (a pinned older version,
        or a run newer than the last ingest), the read raises
        CakeRunNotInVersion rather than reading an older run.
        """
        if cake_db_location is not _REMOVED:
            raise TypeError(
                "cake_db_location was removed: CakeSignal reads the published "
                "code_rundb snapshot. Choose runs with tag= and run=.")
        try:
            tree = _TREES[treename]
        except KeyError:
            raise ValueError(
                "Invalid treename {!r}. Must be eq, efit, prof or "
                "omfit_profs".format(treename)) from None
        if run is not None and not isinstance(run, Mapping):
            raise TypeError("run= takes a {shot: IRI_ID} mapping; "
                            "CakeSignal.runs(shot) lists a shot's runs")

        super().__init__(expression, tree, location=location, dims=dims,
                         data_order=data_order, fetch_units=fetch_units)
        self.treename = tree
        self.tag = type(self).default_tag if tag is None else str(tag)
        self.run = (None if run is None
                    else {int(s): int(i) for s, i in run.items()})

    @classmethod
    def set_default_tag(cls, tag: str) -> None:
        """Change the tag used by CakeSignals created after this call."""
        cls.default_tag = str(tag)

    @classmethod
    def runs(cls, shot: int, tag: Optional[str] = None):
        """A shot's CAKE runs, one row each, as a pandas DataFrame.

        Columns: iri_id, tag, run_date, efit, omfit_profs (upload ids),
        excluded (why the latest-run rule skips it, per tree), latest_efit and
        latest_omfit_profs (the run tag= would read for that tree).
        """
        import pandas as pd

        catalogue = _cake_runs.runs()
        chosen = {}
        rows = []
        for r in catalogue.for_shot(shot):
            if tag is not None and r.tag != tag:
                continue
            for tree in ("efit", "omfit_profs"):
                key = (r.tag, tree)
                if key not in chosen:
                    try:
                        chosen[key] = catalogue.latest(shot, r.tag, tree).iri_id
                    except NoCakeRun:
                        chosen[key] = None
            rows.append(dict(
                iri_id=r.iri_id, tag=r.tag, run_date=r.run_date,
                efit=r.efit, omfit_profs=r.omfit_profs,
                excluded=", ".join(r.excluded),
                latest_efit=chosen[(r.tag, "efit")] == r.iri_id,
                latest_omfit_profs=chosen[(r.tag, "omfit_profs")] == r.iri_id))
        return pd.DataFrame(rows, columns=[
            "iri_id", "tag", "run_date", "efit", "omfit_profs", "excluded",
            "latest_efit", "latest_omfit_profs"])

    def _spec_fields(self):
        # The run choice is part of what the signal reads. With the
        # code_rundb snapshot and the store catalog pinned (a pipeline settles
        # both, a saved snapshot records both), these fields fix the data.
        fields = super()._spec_fields()
        fields["tag"] = self.tag
        fields["run"] = (None if self.run is None
                         else {str(s): i for s, i in sorted(self.run.items())})
        return fields

    def _choose(self, shot):
        catalogue = _cake_runs.runs()
        named = (self.run or {}).get(int(shot))
        if named is None:
            return catalogue.latest(shot, self.tag, self.treename)
        run = catalogue.get(named)
        if run.shot != int(shot):
            raise NoCakeRun("run={{{}: {}}} names a run of shot {}".format(
                shot, named, run.shot))
        if run.upload_id(self.treename) is None:
            raise NoCakeRun("CAKE run {} has no {} upload".format(
                named, self.treename))
        if not run.eligible(self.treename):
            warnings.warn(
                "reading CAKE run {} for shot {} although the latest-run rule "
                "skips it: {}".format(named, shot, ", ".join(run.excluded)),
                CakeRunWarning, stacklevel=3)
        return run

    def gather(self, shot, version=None, snapshot=None):
        run = self._choose(shot)
        upload = run.upload_id(self.treename)
        try:
            return super().gather(shot, version=version, snapshot=snapshot,
                                  tree_shot=upload)
        except Exception as exc:
            if type(exc).__name__ not in _MISSING_TREE:
                raise
            raise CakeRunNotInVersion(
                "{}_{} (CAKE run {}, tag {!r}) is not in the store version "
                "read for shot {} (version={!r}, snapshot={!r}). It was "
                "uploaded after that version was minted, or has not reached "
                "the origin yet. Read a newer version, or pick an older run "
                "with run={{{}: <IRI_ID>}}; CakeSignal.runs({}) lists them."
                .format(self.treename, upload, run.iri_id, run.tag, shot,
                        version, snapshot, shot, shot)) from exc
```

The old `cleanup()` override (it closed the SQLite connection) is gone; `MdsSignal.cleanup` remains.

Export the new names. In `toksearch_d3d/__init__.py`, next to `from .signal.cake import CakeSignal`, add `CakeRunNotInVersion, CakeRunWarning` to that import and `NoCakeRun` from `.signal._cake_runs`; add all three to `__all__` if the module defines one.

- [ ] **Step 4: Run.** `pixi run python -m unittest tests.test_cake_signal tests.test_signal_spec tests.test_cake_runs`: all pass. Note that `MdsSignal.gather` at this point does not accept `tree_shot` unless toksearch 2.27.0 (Part A) is installed; the unit tests mock it, so they pass either way.

- [ ] **Step 5: Commit** (`cake: CakeSignal picks its run from code_rundb (tag=, run=, runs())`).

## Task B3: Remove `iri_logs.db` and its cache

**Files:** Delete `toksearch_d3d/signal/_cake_cache.py`, `tests/test_cake_cache.py`. Modify `toksearch_d3d/data/d3d.yaml`, `recipe/recipe.yaml`, `pixi.toml`, `toksearch_d3d/__init__.py`, `CLAUDE.md`.

- [ ] **Step 1:** `git rm toksearch_d3d/signal/_cake_cache.py tests/test_cake_cache.py`.
- [ ] **Step 2:** In `d3d.yaml` `extra_env`, delete the `CAKE_DB_PATH:` line.
- [ ] **Step 3:** In `recipe/recipe.yaml` run requirements, delete `- filelock >=3`, and delete `- pelicanplatform >=7.24.3,<8` with its four comment lines above it. In `pixi.toml`, delete `filelock = ">=3"` and `pelicanplatform = ">=7.24.3,<8"`. First confirm neither has another user: `git grep -n "filelock\|pelican object\|import pelican" -- toksearch_d3d tests` must print nothing.
- [ ] **Step 4:** In `toksearch_d3d/__init__.py`, change the line-58 comment `# Equilibrium/profile via MDSplus+SQLite` to `# CAKE equilibria/profiles (run from code_rundb)`. In `CLAUDE.md`, replace the `toksearch_d3d.signal.cake` bullet with: "**`toksearch_d3d.signal.cake`**: `CakeSignal` for CAKE equilibria (`eq`) and profiles (`prof`). Picks a run from the published `code_rundb` snapshot (`_cake_runs.py`: latest eligible IRI_ID of `tag=`, or `run={shot: IRI_ID}`), then opens `efit_<upload id>` under the real shot through `MdsSignal.gather(tree_shot=)`."
- [ ] **Step 5:** `pixi install`, then the full suite: `pixi run fdp run python -m unittest discover -s tests -p "test_*.py"`. Expected: OK. A `test_catalog` assertion on `extra_env` keys may need `CAKE_DB_PATH` removed from it; fix any such test to match.
- [ ] **Step 6: Commit** (`cake: drop iri_logs.db, its download cache, CAKE_DB_PATH, filelock and pelicanplatform`).

## Task B4: Floor toksearch at the `tree_shot` release

Needs Task A5 done (toksearch 2.27.0 on `ga-fdp/label/staging`).

- [ ] **Step 1:** In `recipe/recipe.yaml`, both `toksearch >=2.26.0` lines become `toksearch >=2.27.0`, with a comment line above the first: `# 2.27.0: MdsSignal.gather(tree_shot=), which CakeSignal opens CAKE trees through.` In `pixi.toml`, `toksearch = ">=2.27.0"`.
- [ ] **Step 2:** `pixi install`; `pixi list | grep "^toksearch "` shows 2.27.0. Full suite: OK.
- [ ] **Step 3: Commit** `recipe/recipe.yaml pixi.toml pixi.lock` (`recipe: floor toksearch at 2.27.0 (MdsSignal tree_shot)`).

## Task B5: Live tests (needs Task B4 and a token; run them when the user says)

**Files:** Create `tests/test_cake_signal_live.py`.

- [ ] **Step 1: Write them.**

```python
"""CakeSignal against the published code_rundb snapshot and the origin.

Gated like the other live tests: TOKSEARCH_INTEGRATION=yes (testit.py without
--mock) and an FDP environment with BEARER_TOKEN, i.e. under `fdp run`.
Shot 204352 has three CAKE_FDP_ida_lite runs; the newest (2043520006,
efit_20435207) first appears in store version 3.
"""
import os
import unittest

import numpy as np

IP = r"\EFIT::TOP.RESULTS.AEQDSK:IPMHD"


class LiveCake(unittest.TestCase):
    def setUp(self):
        if os.environ.get("TOKSEARCH_INTEGRATION") != "yes":
            self.skipTest("integration test (set via testit.py without --mock)")
        if not os.environ.get("BEARER_TOKEN"):
            self.skipTest("requires BEARER_TOKEN (run under fdp run)")

    def sig(self, **kw):
        from toksearch_d3d import CakeSignal
        return CakeSignal(IP, "eq", tag="CAKE_FDP_ida_lite", **kw)

    def test_latest_reads(self):
        got = self.sig().gather(204352)
        self.assertGreater(np.size(got["data"]), 0)

    def test_latest_is_2043520006(self):
        from toksearch_d3d import CakeSignal
        df = CakeSignal.runs(204352, tag="CAKE_FDP_ida_lite")
        self.assertEqual(int(df[df.latest_efit].iri_id.iloc[0]), 2043520006)

    def test_an_older_version_lacks_the_newest_run(self):
        from toksearch_d3d.signal.cake import CakeRunNotInVersion
        with self.assertRaises(CakeRunNotInVersion):
            self.sig().gather(204352, version=2)

    def test_a_named_older_run_reads(self):
        got = self.sig(run={204352: 2043520004}).gather(204352)
        self.assertGreater(np.size(got["data"]), 0)

    def test_a_shot_below_iri_logs_floor(self):
        got = self.sig().gather(147339)
        self.assertGreater(np.size(got["data"]), 0)

    def test_a_pipeline_across_workers(self):
        from toksearch import Pipeline
        p = Pipeline([204352, 147339])
        p.fetch("ip", self.sig())
        recs = list(p.compute_multiprocessing(num_workers=2))
        self.assertEqual(len(recs), 2)
        for rec in recs:
            self.assertFalse(rec.errors, rec.errors)
```

- [ ] **Step 2: Run them**, with the user's go-ahead: `TOKSEARCH_INTEGRATION=yes pixi run fdp run python -m unittest tests.test_cake_signal_live -v`. Expected: 6 OK. If `test_an_older_version_lacks_the_newest_run` raises a different MDSplus error class than `TreeFOPENR`/`TreeFILE_NOT_FOUND` over the relay, add that class name to `_MISSING_TREE` and to the unit test, and say so in the PR.
- [ ] **Step 3: Commit** (`tests: live CakeSignal reads (204352 re-runs, a pinned older version, 147339)`).

## Task B6: The d3d-efit skill

**Files:** Modify `toksearch_d3d/skills/d3d-efit/SKILL.md`.

- [ ] **Step 1:** Read the skill. Where it lists the EFIT trees (efit01/efit02/efitrt/user trees), add a short section:

```markdown
### CAKE (kinetic EFIT and profiles)

CAKE runs are not efitNN trees. Read them with `CakeSignal`, which picks the
run for you from the published code_rundb snapshot:

    from toksearch_d3d import CakeSignal
    eq = CakeSignal(r"\EFIT::TOP.RESULTS.AEQDSK:IPMHD", "eq", tag="CAKE_FDP_ida_lite")
    ne = CakeSignal(expr, "prof", tag="CAKE_FDP_ida_lite")

- `tag=` selects the CAKE production. The default, `CAKE_FDP`, ends at shot
  207602; `CAKE_FDP_ida_lite` is current. A shot without the tag raises
  `NoCakeRun` listing the tags it has.
- A shot can have several runs of one tag. CakeSignal reads the newest (highest
  IRI_ID) that is not ignored or deleted. `CakeSignal.runs(shot)` lists them;
  `run={shot: IRI_ID}` reads a specific one.
- `CakeRunNotInVersion` means the run is newer than the store version being
  read: read a newer version, or name an older run.
```

- [ ] **Step 2: Commit** (`skills: d3d-efit covers CakeSignal`).

## Task B7: PR (when the user says)

Push `cake-signal` and open a PR **based on `code-rundb`** (PR #80), so the diff shows only this work. The body covers the latest-run rule, `run=`, the removals, and the toksearch 2.27.0 floor, and states the merge order: PR #80 first, then this (retarget to `main` after #80 merges). The release goes through one fdp-core bless with toksearch 2.27.0, which is on hold until the user lifts it.

---

## Self-review

- Spec §3 D1–D9: D1/D2 Task B2; D3/D4 Task B1; D5 Task B2 (`CakeRunNotInVersion`, no fallback); D6 Task B2 (`run=`, `runs()`); D7 Part A; D8 Task B1 (`_CACHE`); D9 Task B3.
- Spec §6 toksearch: shard by tree number (A1), local open + cleanup (A2), remote open + retry (A3), wrapper (A4). Archives fallback unchanged: `_resolve_store_path` still returns `(None, None)` for an unminted unpinned shot, and the open then uses the tree number.
- Spec §8 tests: unit cases in B1/B2; live cases in B5.
- Names used across tasks: `tree_shot` (gather keyword), `tree_number` (`_resolve_store_path`/`_store_path` keyword), `_cake_runs.runs()`, `CakeRuns.latest(shot, tag, tree)`, `CakeRun.upload_id(tree)` / `.eligible(tree)` with tree in `{"efit", "omfit_profs"}`.
