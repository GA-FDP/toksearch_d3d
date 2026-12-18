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
