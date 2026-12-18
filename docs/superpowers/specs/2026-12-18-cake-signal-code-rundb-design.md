# CakeSignal on code_rundb: design

**Date:** 2026-12-18
**Status:** Approved 2026-12-18
**Builds on:** d3d-origin-admin `docs/specs/2026-11-30-code-rundb-snapshot.md` (C1).
Its three parts have shipped or are waiting on one bless: the nightly `code_rundb`
snapshot (C1a, live since 2026-12-18), toksearch 2.26.0 (C1b, staged), and
`connect_code_rundb()` (C1c, toksearch_d3d PR #80).

## 1. Problem

`CakeSignal` has been disabled since it was found to depend on `iri_logs.db`, a
SQLite file copied to the origin by hand. That file:

- stopped at 2026-06-30 and starts at shot 149,058;
- holds only the `CAKE_FDP` tag, through a `blessed_cakes` view that picks one run
  per shot by a rule nobody recorded;
- is not versioned, so a pipeline cannot say which catalogue it used.

`code_rundb` is the source it was copied from, and is now published nightly as a
versioned snapshot (`connect_code_rundb()`). This spec moves CakeSignal onto it and
fixes how a CAKE tree is read from the per-shot versioned store.

## 2. Facts this design rests on

Checked against `code_rundb_20261217T231315Z` and the origin's `views/`
on 2026-12-18.

1. **A CAKE run** is one `IRI_RUN_LOG` row (`IRI_ID`, `SHOT`, `TAG`, `RUN_DATE`,
   `IGNORE`). Its trees are `IRI_UPLOAD_LOG` rows (`IRI_ID`, `UPLOAD_TREE` =
   `EFIT` or `OMFIT_PROFS`, `UPLOAD_ID`, `IGNORE`). `IRI_ID` = shot × 10,000 +
   a sequence number, so it rises with each re-run of a shot.
2. **Trees are files named by upload ID**: `efit_<UPLOAD_ID>.tree` (EFIT
   `UPLOAD_ID` = shot × 100 + NN) and `omfit_profs_<UPLOAD_ID>.tree` (shot × 1000 +
   NNN), under `mdsplus/usershots/`. A re-run gets new upload IDs, so new files.
3. **(shot, tag) is not unique.** 2,696 of 37,319 EFIT (shot, tag) pairs have
   more than one run. Shot 204352 has three `CAKE_FDP_ida_lite` runs
   (IRI_IDs 2043520004–6, Oct 26–28 2026).
4. **The versioned store is additive for CAKE.** Ingest places each upload under
   its real shot (via `PLASMAS`): `views/shots/<bucket>/<shot>/vN/mdsplus/usershots/`.
   A re-run mints a new version holding every earlier run's files plus the new
   ones. 204352 v1 and v2 hold runs …02 and …03, and v3 (minted 2026-11-29)
   adds …04, …05 and …06. A version holds all runs to date, not a "current" one.
5. **Upload-ID collisions.** 416 EFIT upload IDs were logged by two runs, almost
   all an IRI_CAKE01/IRI_CAKE02 pair started seconds apart (shot 208049: both
   logged 20804901, 3 s apart). One file exists, and nothing records whose it is.
   Only 4 involve the current tags.
6. **Deleted uploads.** 1,320 `CAKE_FDP` EFIT uploads are marked deleted in
   `PLASMAS`. The store drops them from later versions.
7. **No client-side file list.** A version's manifest (`vN.manifest.json`) carries
   hashes, not file names, so a client cannot ask "is upload X in version N"
   without opening the tree.
8. **MdsSignal uses one number for two jobs.** `MdsLocalSignal.gather` and the
   remote `_do_gather` pass `shot` both to `_resolve_store_path` (which picks the
   version, the per-shot path and the shared shard) and to `open_tree`. Today
   `CakeSignal.gather` calls `super().gather(upload_id)`, so the store looks for
   shot 20,435,205, finds nothing, and either falls back to `archives/` (unpinned)
   or raises (pinned). It also drops `version=` and `snapshot=`.

## 3. Decisions

| # | Decision | Why |
|---|---|---|
| D1 | CakeSignal stays a standalone `MdsSignal` subclass. No generic EfitSignal. | Other EFIT variants are plain MdsSignal by tree name (decided 2026-12-17). |
| D2 | `tag=` constructor argument, default `"CAKE_FDP"`; `CakeSignal.set_default_tag(tag)` changes the class-wide default. | User decision 2026-12-17. |
| D3 | The latest run is the **highest `IRI_ID`** among the shot's eligible runs for the tag. | Rises monotonically and cannot tie; matches `RUN_DATE` order in the data. |
| D4 | Eligible means: run and both uploads not `IGNORE`, and the tree's upload not deleted in `PLASMAS`, and the upload ID not shared with another run. | Facts 5 and 6. A colliding upload's file may belong to the other run. |
| D5 | **No fallback to an older run.** If the chosen run's tree is not in the version being read, the read fails with an error naming the run, the version and the fix. | Fact 7 makes a cheap presence check impossible. Trying older runs until one opens would return different data for the same code depending on sync timing, silently. |
| D6 | `run=` selects a non-latest run explicitly (section 5). `CakeSignal.runs(shot)` lists the candidates. | User request 2026-12-18: "just in case it's needed". |
| D7 | toksearch's MdsSignal gains a `tree_shot=` keyword on `gather`: resolve the version by `shot`, open the tree at `tree_shot`. | Fact 8. Keeps the version pin keyed by the real shot, which is how the store and the catalog are organised. |
| D8 | Run lookup reads `code_rundb` through `connect_code_rundb()`, once per process per snapshot id, and caches the result. | Workers would otherwise each run a remote DuckDB query per shot. The tables are small (41k runs, 81k uploads). |
| D9 | `iri_logs.db`, `cake_db_location`, `CAKE_DB_PATH` and `_cake_cache.py` are removed. | One source of truth. The `CAKE_DB_PATH` env entry in `d3d.yaml` goes too. |

## 4. The lookup

`toksearch_d3d/signal/_cake_runs.py`, no MDSplus:

```python
@dataclass(frozen=True)
class CakeRun:
    iri_id: int
    shot: int
    tag: str
    run_date: datetime
    efit: int | None          # EFIT UPLOAD_ID
    omfit_profs: int | None   # OMFIT_PROFS UPLOAD_ID
    excluded: tuple[str, ...] # reasons, empty if eligible

def load(conn) -> CakeRuns          # three queries, below
class CakeRuns:
    snapshot: str | None            # conn.snapshot, or None when live
    def for_shot(self, shot) -> list[CakeRun]      # every run, IRI_ID order
    def latest(self, shot, tag, tree) -> CakeRun   # D3 + D4, or raises NoCakeRun
    def get(self, iri_id) -> CakeRun               # raises NoCakeRun if unknown
```

The three queries, all `code_rundb.dbo.X`, which work against both the snapshot and
the live server:

1. `IRI_RUN_LOG`: `IRI_ID, SHOT, TAG, RUN_DATE, IGNORE`.
2. `IRI_UPLOAD_LOG` where `UPLOAD_TREE IN ('EFIT','OMFIT_PROFS')`:
   `IRI_ID, UPLOAD_TREE, UPLOAD_ID, IGNORE`.
3. `PLASMAS` where `tree IN ('EFIT','OMFIT_PROFS') AND deleted = 1`:
   `tree, run_id`, the deleted set.

Exclusion reasons, one string each, so `runs()` can show them: `"ignored"`,
`"upload ignored: efit"`, `"deleted: omfit_profs"`, `"shared upload id: efit"`,
`"no upload: efit"`. A run is eligible for a tree when no reason mentions that
tree or the run as a whole. **Eligibility is per tree**: a run whose
OMFIT_PROFS upload is deleted can still be the latest for `eq`. This matches how
CakeSignal reads: one tree per signal.

`TAG` is compared after `rstrip()`; the empty tag never matches a request.

Caching: a module-level dict keyed by the process's `FDP_SQL_SNAPSHOT_CODE_RUNDB`
value (empty when unpinned), so a process connects once per pin. CakeSignal reads
snapshots only; `live=True` is not exposed. `connect_code_rundb()` honours
`FDP_SQL_SNAPSHOT_CODE_RUNDB` and the pin toksearch settles before workers start,
so every worker in a pipeline loads the same snapshot and agrees on "latest".

`NoCakeRun(LookupError)` says which case it is: no run for the shot, no run with
that tag (listing the tags the shot does have), or runs exist but none is
eligible (listing each run's reasons). It also names the snapshot id.

## 5. The signal

```python
class CakeSignal(MdsSignal):
    default_tag = "CAKE_FDP"

    def __init__(self, expression, treename, *, tag=None, run=None,
                 location=None, dims=("times",), data_order=None,
                 fetch_units=True): ...

    @classmethod
    def set_default_tag(cls, tag: str) -> None: ...

    @classmethod
    def runs(cls, shot: int, tag: str | None = None) -> "pandas.DataFrame": ...
```

- `treename`: `"eq"`/`"efit"` or `"prof"`/`"omfit_profs"`, as today.
- `tag=None` means `CakeSignal.default_tag` **at construction time**, recorded on the
  instance. Changing the default later does not change existing signals, so a
  pipeline's spec does not depend on call order.
- `run=` picks the run:
  - `None` (default): the latest eligible run for `tag` (D3, D4).
  - a `dict` `{shot: iri_id}`: those shots read the named run; shots not in the
    mapping use the latest. An `IRI_ID` that belongs to a different shot raises.
    The named run's own tag is used, and `tag=` is not checked against it, so a
    mapping can reach any run.
  - An explicitly named run **bypasses the eligibility rules** except that its
    tree must have an upload. It warns (`CakeRunWarning`) when the run is
    excluded, giving the reasons. This is the escape hatch: if a scientist knows
    an ignored or colliding run is the right one, they can read it.
- `CakeSignal.runs(shot, tag=None)` returns one row per run: `iri_id, tag,
  run_date, efit, omfit_profs, excluded, latest_efit, latest_omfit_profs` (each
  `latest_*` is True on the run `run=None` would pick for that row's tag and
  tree; two columns because eligibility is per tree). It is how a user finds the `IRI_ID`
  to put in `run=`.
- `_spec_fields()` adds `tag` and `run` (the mapping, or None). With the
  `code_rundb` snapshot and the store catalog both pinned (both are settled by a
  pipeline and recorded by a saved snapshot), the spec determines the data.

`gather(shot, version=None, snapshot=None)`:

1. Look up the run (section 4) and its upload ID for this tree.
2. `super().gather(shot, version=version, snapshot=snapshot, tree_shot=upload_id)`.
3. If the open fails because the tree file is absent at the resolved version,
   raise `CakeRunNotInVersion` naming shot, run, upload ID and version, and
   suggesting either a newer store version or `run=` for an older run (D5).
   Other errors pass through unchanged.

## 6. The toksearch change (D7)

In `toksearch/signal/mds.py`:

- `MdsSignal.gather`, `MdsLocalSignal.gather` and the remote signal's
  `gather`/`_do_gather` take `tree_shot=None` and pass it down. `None` means
  `shot`, so every existing caller is unchanged.
- `_resolve_store_path` gains `tree_number=None` (default: `shot`):
  - the **version and per-shot path** are resolved by `shot`;
  - the **shared shard** is `shard_key(treename, tree_number)`. Uploads not in
    `PLASMAS` live in `shared/efit-20` (upload ID // 1,000,000), not in the real
    shot's shard (`efit-0`), so the shard must follow the file's own number.
- `open_tree(..., shot=tree_shot)` and the tree registry key use the tree number.
  The registry's version-change handling (`MdsConnectionRegistry.open_tree`)
  already keys on (tree, number, version), so two runs of one shot are two
  entries and cannot serve each other's data.
- Cleanup follows the number. `MdsTreeRegistry.open_tree(..., owner_shot=shot)`
  records each number opened for a shot in `_owned[(treename, owner_shot)]`,
  and `close_tree(treename, shot)` closes the shot and every recorded number.
  The record lives in the registry, not the signal, because
  `SignalRegistry.cleanup_shot` calls `cleanup_shot` once per treename: state
  on one signal would leak the trees another signal on that treename opened.
- The unpinned, unminted fallback to `archives/` is unchanged: the archives path
  is built from the tree number, which is what `usershots/efit` is organised by.

This is a toksearch minor release. toksearch_d3d floors on it.

Tests (toksearch): `_resolve_store_path` with `tree_number` gives the real shot's
`vN` path and the tree number's shard; `gather(tree_shot=...)` opens that number
and resolves by `shot` (mocked registry); omitted `tree_shot` is byte-for-byte
today's behaviour for both transports.

## 7. What is removed

- `toksearch_d3d/signal/_cake_cache.py` and `tests/test_cake_cache.py`.
- `cake_db_location` argument and `CAKE_DB_PATH` (`d3d.yaml` `extra_env`).
  Passing `cake_db_location=` raises `TypeError` with a one-line pointer to `tag=`
  and `run=`.
- The `filelock` run dependency (recipe and `pixi.toml`): `_cake_cache.py` is its only user.
- The `iri_logs.db` file on the origin stays until this release is blessed, then
  is removed by hand. The d3d-origin-admin state doc records it.

## 8. Testing

Unit (no network), against a tiny in-memory DuckDB that mimics the three tables:

- latest picks the highest eligible `IRI_ID`; each exclusion reason excludes the
  run for the right tree only; ties cannot occur;
- `NoCakeRun` messages for: unknown shot, unknown tag (lists the shot's tags),
  all excluded (lists reasons);
- `run={shot: iri}` overrides one shot, others use latest; wrong-shot `IRI_ID`
  raises; an excluded named run warns and is read;
- `tag=None` freezes `default_tag` at construction; `set_default_tag` affects only
  later signals;
- `gather` passes `shot`, `version`, `snapshot` and `tree_shot=upload_id` to
  `MdsSignal.gather` (mocked);
- a missing tree at the resolved version becomes `CakeRunNotInVersion`;
- `runs()` columns and the `latest` flag.

Live (gated like the existing live tests, under `fdp run`):

- shot 204352, `tag="CAKE_FDP_ida_lite"`: latest is IRI_ID 2043520006, EFIT
  20435207, and `\ipmhd` (or another scalar node) reads from v3;
- the same with `version=2` raises `CakeRunNotInVersion` (v2 predates the run);
- `run={204352: 2043520004}` reads EFIT 20435205 from v3;
- shot 147339 (below `iri_logs.db`'s floor) reads with `tag="CAKE_FDP_ida_lite"`;
- a pipeline over a few shots, `compute_multiprocessing`, gives the same runs in
  every worker.

## 9. Release

1. toksearch: the `tree_shot` change (section 6), staged as a minor release.
2. toksearch_d3d: this signal, flooring toksearch at that release, stacked on
   C1c (`code-rundb`, PR #80).
3. One fdp-core bless carries toksearch 2.26.0 + the `tree_shot` release (or one
   release containing both) and toksearch_d3d C1c + CakeSignal.
4. Re-enable the CakeSignal tests in `testit.py` and update the
   `toksearch-signal-routing` and `d3d-efit` skills to point at `CakeSignal(tag=...)`.

## 10. Decided at review (2026-12-18)

- **Default tag stays `CAKE_FDP`**, although it ends at shot 207,602 and
  `CAKE_FDP_ida_lite` is current production. Recent shots read with the default
  raise `NoCakeRun`, whose message lists the tags the shot has.
- **Eligibility is per tree** (D4). `eq` and `prof` signals in one pipeline can
  read different runs of a shot when one tree of the newest run is excluded.
