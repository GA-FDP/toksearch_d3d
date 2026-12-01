---
name: toksearch-d3d-fdp
description: fdp CLI for FDP/Pelican data access — fdp run, fdp env, fdp ls, authentication, and available DIII-D data
user-invocable: false
license: Apache-2.0
compatibility: Claude Code
metadata:
  author: GA-FDP
  version: "2.0"
  url: https://ga-fdp.github.io/toksearch/
---

# FDP CLI

The canonical fdp CLI documentation lives in the `toksearch_d3d` package docstring.

Access it with: `help(toksearch_d3d)` or `python -c "help(toksearch_d3d)"`

Covers: fdp run, fdp env, fdp ls, authentication (bearer token), environment variables, available DIII-D data, and DIII-D gotchas.

Under `fdp run`, `MdsSignal`'s default `location=None` reads through the DIII-D mdsip relay (`FDP_MDSIP_URL`); `location='pelican'` reads the tree files over Pelican.
