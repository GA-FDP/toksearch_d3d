# Copyright 2024 General Atomics
# Licensed under the Apache License, Version 2.0.

"""Tests for toksearch_d3d.sql: connect_d3drdb and connect_code_rundb."""

import os
import unittest
from pathlib import Path
from unittest import mock


class TestConnectD3DRDB(unittest.TestCase):
    def test_default_is_a_snapshot(self):
        from toksearch_d3d.sql import connect_d3drdb
        with mock.patch("toksearch.sql.snapshot.connect_tokamak",
                        return_value=mock.sentinel.snap) as fn:
            result = connect_d3drdb()
        fn.assert_called_once_with("d3d", "d3drdb", snapshot=None)
        self.assertIs(result, mock.sentinel.snap)

    def test_explicit_snapshot_is_forwarded(self):
        from toksearch_d3d.sql import connect_d3drdb
        with mock.patch("toksearch.sql.snapshot.connect_tokamak") as fn:
            connect_d3drdb(snapshot="d3drdb_20261005T120000Z")
        fn.assert_called_once_with("d3d", "d3drdb", snapshot="d3drdb_20261005T120000Z")

    def test_live_is_the_old_path_unchanged(self):
        from toksearch_d3d.sql import connect_d3drdb
        with mock.patch("toksearch.sql.mssql.connect_tokamak_sql",
                        return_value=mock.sentinel.conn) as fn:
            result = connect_d3drdb(live=True)
        fn.assert_called_once_with("d3d", "d3drdb")
        self.assertIs(result, mock.sentinel.conn)

    def test_live_forwards_overrides(self):
        from toksearch_d3d.sql import connect_d3drdb
        with mock.patch("toksearch.sql.mssql.connect_tokamak_sql") as fn:
            connect_d3drdb(live=True, db="code_rundb", port=9999)
        fn.assert_called_once_with("d3d", "d3drdb", db="code_rundb", port=9999)

    def test_overrides_without_live_are_refused(self):
        # host/port/credentials are live-database knobs; silently ignoring
        # them against a snapshot would be the fallback this design forbids.
        from toksearch_d3d.sql import connect_d3drdb
        with self.assertRaises(TypeError) as cm:
            connect_d3drdb(db="code_rundb")
        self.assertIn("live=True", str(cm.exception))

    def test_live_and_snapshot_together_are_refused(self):
        from toksearch_d3d.sql import connect_d3drdb
        with self.assertRaises(ValueError):
            connect_d3drdb(live=True, snapshot="d3drdb_x")

    def test_snapshot_errors_are_not_caught(self):
        # No fallback to live: a SnapshotError propagates as itself.
        from toksearch.sql.snapshot import SnapshotError
        from toksearch_d3d.sql import connect_d3drdb
        with mock.patch("toksearch.sql.snapshot.connect_tokamak",
                        side_effect=SnapshotError("no snapshot x")):
            with self.assertRaises(SnapshotError):
                connect_d3drdb()

    @unittest.skipUnless(
        Path("~/.D3DRDB.sybase_login").expanduser().exists()
        or Path("~/D3DRDB.sybase_login").expanduser().exists(),
        "needs ~/.D3DRDB.sybase_login (or ~/D3DRDB.sybase_login)",
    )
    def test_integration_select_1(self):
        """Hits the real d3drdb. Skipped unless the password file exists."""
        from toksearch_d3d.sql import connect_d3drdb
        with connect_d3drdb(live=True) as conn:
            cur = conn.cursor()
            cur.execute("SELECT 1")
            self.assertEqual(cur.fetchone()[0], 1)


class TestCodeRundbLocators(unittest.TestCase):
    def test_d3d_declares_both_code_rundb_locators(self):
        from toksearch.sql.mssql import _discover_catalogs
        locs = [l for l in _discover_catalogs()["d3d"].locators if l.name == "code_rundb"]
        by_kind = {l.kind: l for l in locs}
        self.assertEqual(set(by_kind), {"sql", "sql_snapshot"})
        self.assertEqual(by_kind["sql"].database, "code_rundb")
        self.assertEqual(by_kind["sql"].host, "d3drdb.gat.com")
        self.assertEqual(by_kind["sql_snapshot"].base_url,
                         "pelican://osg-htc.org:443/fdp-d3d/metadata/code_rundb")
        self.assertEqual(by_kind["sql_snapshot"].id_pattern, "code_rundb_*")

    def test_the_pin_variable(self):
        from toksearch.sql.snapshot import env_var
        self.assertEqual(env_var("code_rundb"), "FDP_SQL_SNAPSHOT_CODE_RUNDB")


class TestConnectCodeRundb(unittest.TestCase):
    def test_default_is_a_snapshot(self):
        from toksearch_d3d.sql import connect_code_rundb
        with mock.patch("toksearch.sql.snapshot.connect_tokamak",
                        return_value=mock.sentinel.snap) as fn:
            result = connect_code_rundb()
        fn.assert_called_once_with("d3d", "code_rundb", snapshot=None)
        self.assertIs(result, mock.sentinel.snap)

    def test_explicit_snapshot_is_forwarded(self):
        from toksearch_d3d.sql import connect_code_rundb
        with mock.patch("toksearch.sql.snapshot.connect_tokamak") as fn:
            connect_code_rundb(snapshot="code_rundb_20261201T010000Z")
        fn.assert_called_once_with("d3d", "code_rundb", snapshot="code_rundb_20261201T010000Z")

    def test_live_dials_the_code_rundb_locator(self):
        from toksearch_d3d.sql import connect_code_rundb
        with mock.patch("toksearch.sql.mssql.connect_tokamak_sql",
                        return_value=mock.sentinel.conn) as fn:
            result = connect_code_rundb(live=True, port=9999)
        fn.assert_called_once_with("d3d", "code_rundb", port=9999)
        self.assertIs(result, mock.sentinel.conn)

    def test_overrides_without_live_are_refused(self):
        from toksearch_d3d.sql import connect_code_rundb
        with self.assertRaises(TypeError) as cm:
            connect_code_rundb(port=9999)
        self.assertIn("live=True", str(cm.exception))

    def test_live_and_snapshot_together_are_refused(self):
        from toksearch_d3d.sql import connect_code_rundb
        with self.assertRaises(ValueError):
            connect_code_rundb(live=True, snapshot="code_rundb_x")

    def test_snapshot_errors_are_not_caught(self):
        from toksearch.sql.snapshot import SnapshotError
        from toksearch_d3d.sql import connect_code_rundb
        with mock.patch("toksearch.sql.snapshot.connect_tokamak",
                        side_effect=SnapshotError("no snapshot x")):
            with self.assertRaises(SnapshotError):
                connect_code_rundb()

    @unittest.skipUnless(
        Path("~/.D3DRDB.sybase_login").expanduser().exists()
        or Path("~/D3DRDB.sybase_login").expanduser().exists(),
        "needs ~/.D3DRDB.sybase_login (or ~/D3DRDB.sybase_login)",
    )
    def test_integration_live_reaches_code_rundb(self):
        from toksearch_d3d.sql import connect_code_rundb
        with connect_code_rundb(live=True) as conn:
            cur = conn.cursor()
            cur.execute("SELECT DB_NAME()")
            self.assertEqual(cur.fetchone()[0], "code_rundb")


if __name__ == "__main__":
    unittest.main()
