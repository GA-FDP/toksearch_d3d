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
