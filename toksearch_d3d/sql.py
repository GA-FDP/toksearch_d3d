# Copyright 2024 General Atomics
# Licensed under the Apache License, Version 2.0.

"""D3D-specific SQL helpers.

`connect_d3drdb()` returns a connection to a published **snapshot** of
d3drdb -- the same thing on-site and off, so one script gives one answer
wherever it runs -- and `connect_d3drdb(live=True)` dials the live SQL
Server as before. Neither falls back to the other. Everything else is
delegated to the generic `toksearch.sql` API. `connect_code_rundb()` does
the same for code_rundb, the second database on that server (PLASMAS, and
CAKE's IRI_RUN_LOG and IRI_UPLOAD_LOG).
"""

import toksearch.sql.mssql as _mssql
import toksearch.sql.snapshot as _snapshot


def _connect(name, live, snapshot, overrides):
    if live and snapshot is not None:
        raise ValueError("live=True and snapshot= are incompatible: a snapshot "
                         "is a published copy, not the live database")
    if live:
        return _mssql.connect_tokamak_sql("d3d", name, **overrides)
    if overrides:
        raise TypeError(
            "{} apply to the live database only; pass live=True with them. "
            "A snapshot has no host, port or credentials of its own.".format(
                ", ".join(sorted(overrides))))
    return _snapshot.connect_tokamak("d3d", name, snapshot=snapshot)


def connect_d3drdb(*, live=False, snapshot=None, **overrides):
    """Connect to the D3D shot-metadata database.

    By default: the newest published snapshot of d3drdb (or the one this
    process is pinned to -- see `toksearch.sql.snapshot.resolve`), read
    remotely through DuckDB. Your T-SQL runs unchanged. The first call in
    a process issues a `SnapshotNotice` naming the snapshot.

    Arguments:
        live: dial the live SQL Server at d3drdb.gat.com instead. Needs
            the GA network and ~/D3DRDB.sybase_login. Keyword overrides
            (`db=`, `host=`, `port=`, `username=`, `password=`,
            `password_file=`) apply here and only here.
        snapshot: a snapshot id such as "d3drdb_20261005T120000Z", when
            you want a specific one. Incompatible with `live`.

    Returns a DB-API-shaped connection either way: `cursor()`, `with`,
    and `pd.read_sql(sql, conn)` all work.

    A snapshot stops at a shot ceiling, so the newest shots are absent:
    `conn.manifest["source"]["shot_ceiling"]` tells you where, and
    `live=True` reaches them on-site. Off-site a snapshot needs
    `BEARER_TOKEN`, so run under `fdp run`.

    Raises:
        toksearch.sql.snapshot.SnapshotError: the snapshot could not be
            located or read. Never silently replaced by the live database.
        ValueError: `live=True` together with `snapshot=`.
        TypeError: overrides without `live=True`.
    """
    return _connect("d3drdb", live, snapshot, overrides)


def connect_code_rundb(*, live=False, snapshot=None, **overrides):
    """Connect to code_rundb, the analysis codes' run database.

    The second database on the d3drdb server: PLASMAS (each code run's id,
    shot and tree), the per-code *_DETAILS tables, and CAKE's IRI_RUN_LOG
    and IRI_UPLOAD_LOG (which EFIT and OMFIT_PROFS upload ids belong to
    which CAKE run).

    By default: the newest published snapshot (or the one this process is
    pinned to -- FDP_SQL_SNAPSHOT_CODE_RUNDB, see
    `toksearch.sql.snapshot.resolve`), read remotely through DuckDB. T-SQL
    runs unchanged, including OMFIT's `code_rundb.dbo.X` spelling.

    Arguments:
        live: dial the live SQL Server at d3drdb.gat.com instead. Needs
            the GA network and ~/D3DRDB.sybase_login. Keyword overrides
            (`host=`, `port=`, `username=`, `password=`, `password_file=`)
            apply here and only here.
        snapshot: a snapshot id such as "code_rundb_20261201T010000Z".
            Incompatible with `live`.

    A snapshot has no shot ceiling: code_rundb gains rows for old shots as
    well as new ones. PLASMAS, MDSTRANSFER and IRI_UPLOAD_LOG stop at the
    key recorded in `conn.manifest` (each table's `watermark`); rows
    written since are only in `live=True`. Off-site a snapshot needs
    `BEARER_TOKEN`, so run under `fdp run`.

    Raises:
        toksearch.sql.snapshot.SnapshotError: the snapshot could not be
            located or read. Never silently replaced by the live database.
        ValueError: `live=True` together with `snapshot=`.
        TypeError: overrides without `live=True`.
    """
    return _connect("code_rundb", live, snapshot, overrides)


__all__ = ["connect_d3drdb", "connect_code_rundb"]
