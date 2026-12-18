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

"""
toksearch_d3d — DIII-D signal classes and FDP CLI for the TokSearch framework.

Extends ``toksearch`` with DIII-D-specific signal types (PtDataSignal,
RDataSignal, CakeSignal) and the ``fdp`` CLI for Pelican/OSDF data access.
IMAS IDS access (``ImasSignal``) lives in the separate ``toksearch_imas``
package.
For core Pipeline documentation, see ``help(toksearch)``.

Invocation
==========

Two ways to configure the FDP environment:

**1. Python-side setup** (preferred for scripts and notebooks)::

    from toksearch_d3d import setup_environment
    setup_environment()           # then import signal classes and run pipelines

    # Override individual variables as needed:
    setup_environment(PTDATA_LOC="2", BEARER_TOKEN="...")

**2. CLI wrapper** (preferred when launching a subprocess)::

    pixi run fdp run python <script.py>

``setup_environment`` and ``fdp run`` apply the same defaults: XRootD plugin
paths, MDSplus tree paths, PTData configuration. The bearer token is
resolved from the ``bearer_token`` argument, then ``$BEARER_TOKEN``, then
``~/.fdp/token``.

``connect_d3drdb()`` reads a published snapshot of d3drdb over the same
token, so run d3drdb scripts under ``fdp run`` too (see "Shot List from
d3drdb").

Imports
=======

::

    from toksearch import Pipeline
    from toksearch_d3d import PtDataSignal     # DIII-D PTDATA diagnostics
    from toksearch_imas import ImasSignal      # IMAS IDS paths (separate package)
    from toksearch_d3d import CakeSignal       # CAKE equilibria/profiles (run from code_rundb)
    from toksearch_d3d.sql import connect_d3drdb   # Shot metadata DB (d3drdb)

Import ``PtDataSignal`` from ``toksearch_d3d``, **not** ``toksearch``.

PtDataSignal
============

Fetches DIII-D PTDATA time-series diagnostics.  Times in **milliseconds**::

    sig = PtDataSignal('ip')
    result = sig.fetch(202161)   # {'data': ndarray, 'times': ndarray, 'units': dict}

Constructor::

    PtDataSignal(pointname, remote=True, ical=1, keep_header=False,
                 fetch_times=True, fetch_units=True)

Common point names:

==========  ============================
Point       Description
==========  ============================
ip          Plasma current (A)
dssdenest   Line-averaged electron density
btor        Toroidal magnetic field
pinj        NBI power (unreliable for recent shots — prefer toksearch_imas)
echpwr      ECH power
prad        Radiated power
wmhd        MHD stored energy
==========  ============================

Pinning a shot to a stored version
----------------------------------

The version travels with the SHOT, not the signal -- one PtDataSignal serves
every shot in a pipeline, so a constructor kwarg would mean "v2 of
everything".  Put it in the shot list::

    Pipeline([
        {'shot': 202159, 'version': 2},
        {'shot': 202160, 'catalog': 'catalog_20260901T000000'},
        {'shot': 202161},                  # unpinned
    ])

A pin is a GUARANTEE, not a preference: if the requested version cannot be
served you get an error in ``record['errors']``, never data from a different
version.  Silent fallback would make a reproduction run look successful while
reading different bytes than the run it reproduces.

``version`` and ``snapshot`` are reserved Record fields alongside ``shot`` and
``errors`` -- they survive ``keep()`` and cannot be deleted, so a routine
``keep(['max_ip'])`` cannot strip the provenance saying which bytes produced
``max_ip``.  Read them back with an explicit default, since ``Record.get``
requires one::

    version = rec.get('version', None)     # not rec.get('version')

Requires toksearch >= 2.12.0 and ptdata >= 2.6.0 (both floored by
toksearch_d3d 0.13.0, so a correct environment cannot silently drop a pin).

IMAS IDS data
=============

``ImasSignal``, ``D3dImasSignal`` and ``list_imas_fields`` moved to the
separate ``toksearch_imas`` package, which depends on ``toksearch_d3d``::

    from toksearch_imas import ImasSignal, list_imas_fields

``from toksearch_d3d import ImasSignal`` still works while ``toksearch_imas``
is installed, with a ``DeprecationWarning``; it will be removed. See
``help(toksearch_imas)`` for leaf and prefix paths, ``layout=``, ragged
arrays, ``split_by='channel'``, the NBI power recipe, and common IDS paths.

Shot List from d3drdb
=====================

``connect_d3drdb()`` returns the newest **published snapshot** of d3drdb,
read remotely (Parquet on the FDP origin, through DuckDB), on-site and off.
Run under ``fdp run``, which supplies the token. Your T-SQL runs unchanged::

    import pandas as pd
    from toksearch_d3d.sql import connect_d3drdb

    with connect_d3drdb() as conn:
        df = pd.read_sql(
            \"\"\"SELECT s.shot, s.entered
            FROM shots s JOIN shots_type st ON s.shot = st.shot
            WHERE st.shot_type = 'plasma'
              AND s.entered >= '2024-06-01'\"\"\",
            conn,
        )
        print(conn.snapshot)          # e.g. d3drdb_20261006T135944Z
    shots = df['shot'].tolist()

- A snapshot stops at a **shot ceiling**,
  ``conn.manifest["source"]["shot_ceiling"]``; the newest shots are only in
  the live database.
- ``connect_d3drdb(live=True)`` dials the live SQL Server instead: on-site
  only, needs ``~/D3DRDB.sybase_login``. Neither falls back to the other.
  ``connect_d3drdb(live=True)`` sets ``TDSVER`` for you; only the deprecated
  ``toksearch.sql.mssql.connect_d3drdb`` needs ``TDSVER="7.0"`` exported.
- Result column names follow the query's spelling (``SELECT shot`` ->
  ``shot``), as on SQL Server; ``SELECT *`` returns the stored names
  (``SHOT``), also as on SQL Server. Requires toksearch >= 2.18.2.
- Pin a run with ``connect_d3drdb(snapshot="d3drdb_<stamp>")`` or
  ``FDP_SQL_SNAPSHOT_D3DRDB``.

Key tables: ``shots`` (shot number, ``entered`` timestamp),
``shots_type`` (``shot_type``: 'plasma', 'calibration', etc.).
Join on ``shots.shot = shots_type.shot``. The ``toksearch-d3d-d3drdb``
skill has the table guide, what T-SQL works, and what a snapshot excludes.

fdp CLI
=======

``fdp run <cmd>``
    Execute a command with all FDP environment variables configured.

``fdp env``
    Print ``export VAR=value`` lines for shell eval: ``eval $(fdp env)``.

``fdp ls <path>``
    List files/directories on the FDP origin server via XRootD.

Authentication: ``~/.fdp/token`` file (preferred), ``BEARER_TOKEN`` env var,
or ``-t TOKEN`` flag.

DIII-D Gotchas
==============

- ``connect_d3drdb()`` is a published snapshot, not the live database:
  shots above its ceiling are missing; ``live=True`` reaches them on-site
- ``PtDataSignal('pinj')`` returns "Invalid shot number" for recent shots —
  use ``toksearch_imas.ImasSignal('nbi.unit.power_launched.data')`` instead
- ``PTDATA2`` TDI expressions work under ``fdp run``; the fork-after-XrdCl hang is fixed in ``xrdcl-pelican-fdp`` 0.3.0
- All DIII-D MDSplus trees (not just ``efit01``) are on the FDP Pelican origin
- PTData JSON index has a coverage cap (~shot 201,299) — use
  ``toksearch_imas.ImasSignal`` for newer shots
- ``pathlib.Path()`` mangles ``pelican://`` URLs — use f-strings
"""

# The signal imports below pull in libd3 (PTData) and libXrdCl
# transitively. Both libraries read env vars in their static
# initializers — libXrdCl needs XRD_PLUGINCONFDIR to register the
# Pelican plugin, and libd3 needs PTDATA_LOC=1 plus PTDATA_JSON_INDEX_DIR
# to route through Pelican instead of falling back to the legacy
# PTATHENA RPC. Populate the full FDP env (generic + d3d-specific) NOW,
# before those imports, so a bare ``import toksearch_d3d`` works without
# ``fdp run``.
#
# XRD_PLUGINCONFDIR is set FIRST with stdlib only, because just
# *importing* anything from fdp triggers fdp/__init__.py →
# fdp.filesystem → XRootD.client, which loads libXrdCl and reads
# XRD_PLUGINCONFDIR in its static initializer. We have to beat that
# load — even a "from fdp.environment import ..." is too late.
import os as _os
import sys as _sys
_conda_prefix = (_os.environ.get("CONDA_PREFIX")
                 or _os.path.dirname(_os.path.dirname(_sys.executable)))
_os.environ.setdefault(
    "XRD_PLUGINCONFDIR",
    _os.path.join(_conda_prefix, "etc", "xrootd", "client.plugins.d"),
)
from fdp.environment import build_device_config as _fdp_build_device_config
from fdp.environment import _resolve_device_handle as _fdp_resolve_device_handle
from fdp.environment import apply_environment as _fdp_apply_environment
from fdp.environment import resolve_bearer_token as _fdp_resolve_bearer_token
from fdp.auth import bearer_env as _fdp_bearer_env
_fdp_handle = _fdp_resolve_device_handle("d3d")
_fdp_cfg = _fdp_build_device_config(_fdp_handle)
_fdp_apply_environment(_fdp_cfg, _os.environ)
# The Pelican plugin copies BEARER_TOKEN once, when libXrdCl loads below;
# a token set after this point (e.g. by setup_environment()) is ignored.
_fdp_token_env = _fdp_bearer_env(_fdp_handle)
_fdp_token = _fdp_resolve_bearer_token(_fdp_handle)
if _fdp_token_env and _fdp_token:
    _os.environ[_fdp_token_env] = _fdp_token
del _os, _sys, _conda_prefix
del _fdp_build_device_config, _fdp_resolve_device_handle, _fdp_apply_environment, _fdp_cfg
del _fdp_resolve_bearer_token, _fdp_bearer_env, _fdp_handle, _fdp_token_env, _fdp_token

# Patches the DIII-D servers and PTDATA support into
# toksearch.interfaces.req_interface.
from .interfaces import req_interface as _req_interface

from .signal.ptdata import PtDataSignal
from .signal.ptdata import RDataSignal
from .signal.cake import CakeSignal, CakeRunNotInVersion, CakeRunWarning
from .signal._cake_runs import NoCakeRun

_MOVED_TO_TOKSEARCH_IMAS = frozenset({"ImasSignal", "D3dImasSignal", "list_imas_fields"})


def __getattr__(name):
    # No declared dependency on toksearch_imas: it depends on this package,
    # so declaring it here would make a cycle.
    if name not in _MOVED_TO_TOKSEARCH_IMAS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    try:
        import toksearch_imas
    except ImportError as exc:
        raise ImportError(
            f"{name} moved to the toksearch_imas package. Install it with "
            "`conda install -c ga-fdp -c conda-forge toksearch_imas`, then "
            f"`from toksearch_imas import {name}`.",
            name="toksearch_imas",
        ) from exc
    import warnings
    warnings.warn(
        f"toksearch_d3d.{name} moved to toksearch_imas; use "
        f"`from toksearch_imas import {name}`. The toksearch_d3d name will "
        "be removed.",
        DeprecationWarning,
        stacklevel=2,
    )
    return getattr(toksearch_imas, name)

from .fdp import setup_environment

from . import _version
__version__ = _version.get_versions()['version']

__llm_description__ = (
    "toksearch_d3d - DIII-D signal classes (PtDataSignal, RDataSignal, "
    "CakeSignal) + FDP/Pelican data access via the `fdp` CLI"
)
