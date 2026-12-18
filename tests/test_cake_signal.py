import pickle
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


def _gather_2_27(self, shot, version=None, snapshot=None, tree_shot=None):
    """MdsSignal.gather's signature from toksearch 2.27.0 on."""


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
        g = mock.patch.object(MdsSignal, "gather", autospec=_gather_2_27,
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

    def test_a_named_run_without_the_tree_raises(self):
        runs, uploads = fx.shot_204352()
        uploads = [u for u in uploads
                   if not (u[0] == 2043520004 and u[1] == "OMFIT_PROFS")]
        self.catalogue = _cake_runs.load(fx.build(runs, uploads))
        _cake_runs.runs.return_value = self.catalogue
        with self.assertRaises(NoCakeRun):
            self.sig("prof", run={204352: 2043520004}).gather(204352)

    def test_a_named_eligible_run_does_not_warn(self):
        with warnings.catch_warnings():
            warnings.simplefilter("error", CakeRunWarning)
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
        self.assertIn("tree path is wrong", msg)
        self.assertIsInstance(cm.exception.__cause__, TreeFOPENR)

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

    def test_tag_and_run_survive_pickle(self):
        s = self.sig(tag="CAKE_FDP_ida_lite", run={204352: 2043520004})
        restored = pickle.loads(pickle.dumps(s))
        self.assertEqual(restored.spec(), s.spec())
        self.assertEqual((restored.tag, restored.run),
                         ("CAKE_FDP_ida_lite", {204352: 2043520004}))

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
