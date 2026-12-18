import os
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
        self.assertFalse(c.get(2043520006).eligible("efit"))
        self.assertFalse(c.get(2043520006).eligible("omfit_profs"))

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

    def test_the_snapshot_id_names_where_it_looked(self):
        conn = mock.MagicMock(wraps=fx.build(*fx.shot_204352()))
        conn.snapshot = "code_rundb_X"
        with self.assertRaises(NoCakeRun) as cm:
            load(conn).latest(1, "CAKE_FDP", "efit")
        self.assertIn("code_rundb_X", str(cm.exception))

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

    def test_an_unset_pin_is_cached_too(self):
        connect = mock.MagicMock()
        connect.return_value.__enter__.side_effect = (
            lambda: fx.build(*fx.shot_204352()))
        with mock.patch.dict("os.environ", clear=False):
            os.environ.pop("FDP_SQL_SNAPSHOT_CODE_RUNDB", None)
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
