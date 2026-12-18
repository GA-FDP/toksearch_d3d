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
    blocked: frozenset = frozenset()

    def upload_id(self, tree):
        """The upload id of ``tree`` ("efit" or "omfit_profs"), or None."""
        return getattr(self, tree)

    def eligible(self, tree):
        """Whether the latest-run rule may pick this run for ``tree``."""
        return tree not in self.blocked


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
        iri, uid = int(iri), int(uid)
        # No run has two uploads of one tree (checked 2026-12-18); if one
        # appears, the higher id is the later upload.
        prev = uploads.setdefault(iri, {}).get(tree)
        if prev is None or uid > prev[0]:
            uploads[iri][tree] = (uid, bool(ignored))
        owners.setdefault((tree, uid), set()).add(iri)
    deleted = {(t, int(r)) for t, r in _rows(conn, _DELETED_SQL)}

    by_shot = {}
    for iri, shot, tag, run_date, ignored in _rows(conn, _RUNS_SQL):
        iri = int(iri)
        reasons = ["ignored"] if ignored else []
        blocked = set(TREES.values()) if ignored else set()
        ids = {}
        for tree, name in TREES.items():
            up = uploads.get(iri, {}).get(tree)
            if up is None:
                ids[name] = None
                reasons.append("no upload: " + name)
                blocked.add(name)
                continue
            uid, up_ignored = up
            ids[name] = uid
            if up_ignored:
                reasons.append("upload ignored: " + name)
                blocked.add(name)
            if (tree, uid) in deleted:
                reasons.append("deleted: " + name)
                blocked.add(name)
            if len(owners[(tree, uid)]) > 1:
                reasons.append("shared upload id: " + name)
                blocked.add(name)
        run = CakeRun(iri, int(shot), (tag or "").rstrip(), run_date,
                      ids["efit"], ids["omfit_profs"], tuple(reasons), frozenset(blocked))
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
