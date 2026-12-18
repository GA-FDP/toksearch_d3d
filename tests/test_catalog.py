# Copyright 2024 General Atomics
# Licensed under the Apache License, Version 2.0.

"""Tests that the toksearch_d3d catalog data ships and validates."""

import unittest


class TestD3DCatalog(unittest.TestCase):
    def test_d3d_yaml_validates(self):
        from fdp_schema import load_tokamak
        from toksearch_d3d.data import d3d_yaml
        t = load_tokamak(d3d_yaml)
        self.assertEqual(t.name, "d3d")
        self.assertEqual(len(t.locators), 8)  # d3drdb and code_rundb each have sql + sql_snapshot
        kinds = {l.kind for l in t.locators}
        self.assertEqual(kinds, {"mds_tree", "mdsip", "ptdata_indexed", "sql",
                                 "sql_snapshot", "cmf_store"})
        store = next(l for l in t.locators if l.kind == "cmf_store")
        self.assertEqual(
            store.write_url,
            "https://fdp-d3d-origin.nationalresearchplatform.org:8443/fdp-d3d")
        self.assertEqual(store.store_path, "/cmf/store")
        self.assertEqual(store.users_path, "/users")
        # Write tokens are not BEARER_TOKEN; fdp.auth.bearer_env must keep
        # finding the read token's variable on the other locators.
        self.assertIsNone(store.auth)
        mdsip = next(l for l in t.locators if l.kind == "mdsip")
        self.assertEqual(mdsip.url, "fdp://fdp-d3d-origin.nationalresearchplatform.org:8443/mdsip")
        self.assertEqual(mdsip.auth.env, "BEARER_TOKEN")
        snap = next(l for l in t.locators if l.kind == "sql_snapshot")
        self.assertEqual(snap.name, "d3drdb")
        self.assertEqual(snap.base_url, "pelican://osg-htc.org:443/fdp-d3d/metadata/d3drdb")
        self.assertEqual(snap.id_pattern, "d3drdb_*")
        self.assertEqual(snap.auth.env, "BEARER_TOKEN")

    def test_entry_point_registered(self):
        from importlib.metadata import entry_points
        eps = list(entry_points(group="fdp_schema.catalogs"))
        names = [ep.name for ep in eps]
        self.assertIn("d3d", names)

    def test_entry_point_load_returns_readable_traversable(self):
        from importlib.metadata import entry_points
        from fdp_schema import load_tokamak
        eps = entry_points(group="fdp_schema.catalogs")
        d3d_ep = next(ep for ep in eps if ep.name == "d3d")
        source = d3d_ep.load()
        # Should be readable via load_tokamak directly.
        t = load_tokamak(source)
        self.assertEqual(t.name, "d3d")


if __name__ == "__main__":
    unittest.main()
