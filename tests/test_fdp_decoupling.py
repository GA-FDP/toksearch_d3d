# Copyright 2024 General Atomics
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#    http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Tests for the toksearch_d3d -> fdp switch-over.

Verifies:
  - The d3d tokamak is discoverable via the fdp_schema.catalogs entry point.
  - toksearch_d3d.setup_environment() back-compat wrapper delegates to
    fdp.setup_environment(device="d3d").
  - ``import toksearch_d3d`` leaves the environment alone, and
    setup_environment() called after the imports still enables Pelican
    reads from a fresh process that doesn't go through ``fdp run``.
"""

import os
import subprocess
import sys
import textwrap
import unittest
from unittest import mock


class TestCatalogContribution(unittest.TestCase):
    """Verify the fdp_schema.catalogs entry point is registered and works."""

    def test_d3d_in_catalog(self):
        from fdp.catalog import catalog
        self.assertIn("d3d", catalog)

    def test_d3d_catalog_has_origin_server(self):
        from fdp.catalog import catalog
        handle = catalog["d3d"]
        self.assertIn("fdp-d3d", handle.schema.origin_server)

    def test_d3d_catalog_has_mds_locator(self):
        from fdp.catalog import catalog
        handle = catalog["d3d"]
        mds = [l for l in handle.schema.locators if l.kind == "mds_tree"]
        self.assertTrue(len(mds) > 0)
        self.assertTrue(any("fdp-d3d" in p for m in mds for p in m.search_path))

    def test_d3d_catalog_has_ptdata_locator(self):
        from fdp.catalog import catalog
        handle = catalog["d3d"]
        ptd = [l for l in handle.schema.locators if l.kind == "ptdata_indexed"]
        self.assertTrue(len(ptd) > 0)
        self.assertIn("fdp-d3d", ptd[0].index_dir)


class TestSetupEnvironmentWrapper(unittest.TestCase):
    def test_wrapper_calls_fdp_setup_environment_with_d3d(self):
        try:
            import fdp.environment  # noqa: F401
        except ImportError:
            self.skipTest("fdp package not installed yet")
        from toksearch_d3d.fdp import setup_environment
        # The wrapper imports the inner function as
        # `_fdp_setup_environment` from `fdp.environment`; we patch at the
        # toksearch_d3d.fdp module level to intercept that bound name.
        with mock.patch("toksearch_d3d.fdp._fdp_setup_environment") as su:
            setup_environment()
        su.assert_called_once()
        self.assertEqual(su.call_args.kwargs.get("device"), "d3d")


class TestSetupEnvironmentIntegration(unittest.TestCase):
    """End-to-end: setup_environment(), called after the signal classes (and
    with them ptdata and MDSplus) are imported, enables Pelican access from a
    fresh Python process that inherits no FDP env vars. The native libraries
    read their settings per open, not when they load."""

    def test_pelican_fetch_from_fresh_python_subprocess(self):
        bearer = os.environ.get("BEARER_TOKEN")
        conda_prefix = os.environ.get("CONDA_PREFIX")
        if not bearer or not conda_prefix:
            self.skipTest("requires BEARER_TOKEN and CONDA_PREFIX")

        clean_env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": os.environ.get("HOME", ""),
            "CONDA_PREFIX": conda_prefix,
            "BEARER_TOKEN": bearer,
        }
        # Pass through proxy settings if the host requires them to reach the
        # Pelican origin -- these aren't part of the FDP setup we're testing.
        for k in ("http_proxy", "https_proxy", "no_proxy", "all_proxy",
                  "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY", "ALL_PROXY"):
            if k in os.environ:
                clean_env[k] = os.environ[k]

        script = textwrap.dedent("""
            from toksearch_d3d import setup_environment, PtDataSignal
            setup_environment()
            res = PtDataSignal("ip").fetch(165920)
            assert len(res["data"]) > 1, "empty data"
            print("OK")
        """)

        result = subprocess.run(
            [sys.executable, "-c", script],
            env=clean_env,
            capture_output=True,
            text=True,
            # Generous timeout: CI Pelican fetch can be slower than
            # local. Locally this completes in ~90s.
            timeout=300,
        )
        self.assertEqual(
            result.returncode, 0,
            f"subprocess failed.\nstdout:\n{result.stdout}\nstderr:\n{result.stderr}",
        )
        self.assertIn("OK", result.stdout)


def _jwt(lifetime=86400):
    import base64, json, time
    enc = lambda b: base64.urlsafe_b64encode(b).rstrip(b"=").decode()
    payload = json.dumps({"exp": int(time.time()) + lifetime}).encode()
    return f"{enc(b'{}')}.{enc(payload)}.sig"


def _fresh_env(home):
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(home)}
    for k in ("CONDA_PREFIX", "PYTHONPATH", "http_proxy", "https_proxy", "no_proxy",
              "HTTP_PROXY", "HTTPS_PROXY", "NO_PROXY"):
        if k in os.environ:
            env[k] = os.environ[k]
    return env


class TestImportLeavesEnvironmentAlone(unittest.TestCase):
    """Importing toksearch_d3d must not set any device's environment: fdp
    imports it to list devices, and a d3d value set then would beat the
    device the user selected (GA-FDP/toksearch_d3d#48)."""

    def test_import_sets_no_fdp_variables(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td) / ".fdp" / "cache"
            cache.mkdir(parents=True)
            (cache / "d3d.token").write_text(_jwt())
            script = ("import os, json; before = dict(os.environ); "
                      "import toksearch_d3d; "
                      "print(json.dumps(sorted(k for k in os.environ "
                      "if before.get(k) != os.environ[k])))")
            out = subprocess.run([sys.executable, "-c", script],
                                 env=_fresh_env(td), capture_output=True,
                                 text=True, timeout=120)
        self.assertEqual(out.returncode, 0, out.stderr)
        import json
        changed = json.loads(out.stdout.strip().splitlines()[-1])
        for key in ("default_tree_path", "BEARER_TOKEN", "PTDATA_LOC",
                    "PTDATA_JSON_INDEX_DIR", "FDP_STORE_ROOT", "FDP_MDSIP_URL"):
            self.assertNotIn(key, changed)

    def test_mds_fetch_with_setup_after_import(self):
        from pathlib import Path
        cached = Path.home() / ".fdp" / "cache" / "d3d.token"
        if not cached.exists() or not os.environ.get("CONDA_PREFIX"):
            self.skipTest("requires `fdp login` cache and CONDA_PREFIX")
        from fdp.auth import _is_unexpired
        if not _is_unexpired(cached.read_text().strip()):
            self.skipTest("cached d3d token is expired")
        script = textwrap.dedent(r"""
            import MDSplus, toksearch_d3d
            from toksearch import MdsSignal
            toksearch_d3d.setup_environment()
            res = MdsSignal(r'\ipmhd', 'efit01', location='pelican').fetch(198873)
            assert len(res["data"]) > 1, "empty data"
            print("OK")
        """)
        result = subprocess.run([sys.executable, "-c", script],
                                env=_fresh_env(Path.home()),
                                capture_output=True, text=True, timeout=300)
        self.assertEqual(result.returncode, 0,
                         f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        self.assertIn("OK", result.stdout)


if __name__ == "__main__":
    unittest.main()
