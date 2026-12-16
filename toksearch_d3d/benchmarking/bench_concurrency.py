"""Benchmark signal fetch concurrency against the FDP origin server.

Systematically varies the number of worker processes and measures
throughput, error rates, and per-shot fetch latency to characterize
server-side concurrency limits.

Supports two modes:
  ptdata — PtDataSignal (small scalar time-series, e.g. "ip")
  mds    — MdsSignal, read over the chosen transport (larger arrays, e.g. "\\psirz" from efit01)

Transports (--transport, default pelican), each isolated by environment so a
misconfiguration fails instead of falling back to another tier:
  pelican — Pelican/OSDF per-object reads under `fdp run`: PTDATA through the
            JSON index, trees through the mdsip-pelican thick client
  onsite  — on-site ptserver (athena) and mdsip server (atlas); index, SYS_D3
            and the FDP store variables are cleared
  beegfs  — direct BeeGFS file reads from a DTN; ptserver chain emptied
  fdp     — the origin's exthandler services: fdp:// mdsip for trees and the
            HTTP point endpoint for PTDATA; index, tree paths and ptserver
            chain cleared so the tree-file and index tiers cannot answer
Other flags: --repeats N (repeat the worker sweep), --label TEXT (stored in
every CSV row), --shot-list FILE (explicit shots, one per line, replaces
--shots/--start-shot), --ptservers HOST:NAME (override PTDATA_PTSERVERS, for controls).

Worker processes are reused (loky) across worker counts and repeats, so only
the very first sweep step is cold.

Usage:
    fdp run python -m toksearch_d3d.benchmarking.bench_concurrency
    fdp run python -m toksearch_d3d.benchmarking.bench_concurrency --mode mds --shots 100
    fdp run python -m toksearch_d3d.benchmarking.bench_concurrency --workers 1,2,4,8,16 --shots 200
    fdp run python -m toksearch_d3d.benchmarking.bench_concurrency --output results.csv
    python -m toksearch_d3d.benchmarking.bench_concurrency --transport onsite --repeats 3 --label dtn1
"""

import argparse
import csv
import datetime
import glob
import os
import re
import socket
import statistics
import time

from toksearch import MdsSignal, Pipeline
# Imported at module top ON PURPOSE: importing toksearch_d3d runs
# apply_environment(), which setdefault()s PTDATA_JSON_INDEX_DIR, FDP_STORE_ROOT,
# default_tree_path etc. apply_transport must run AFTER this so its pops stick.
from toksearch_d3d import PtDataSignal


def expand_signals(specs):
    """Expand bracket patterns in signal specs.

    Supports:
        [1-9]   → digits 1 through 9
        [a,b,c] → literal alternatives

    Examples:
        pcf[1-9]a      → pcf1a, pcf2a, ..., pcf9a
        pcf[1-9][a,b]  → pcf1a, pcf1b, pcf2a, pcf2b, ..., pcf9a, pcf9b
    """
    expanded = []
    for spec in specs:
        results = [spec]
        # Repeatedly expand the first bracket group until none remain
        changed = True
        while changed:
            changed = False
            new_results = []
            for s in results:
                m = re.search(r'\[([^\]]+)\]', s)
                if not m:
                    new_results.append(s)
                    continue
                changed = True
                inner = m.group(1)
                # Check for range pattern like 1-9
                range_match = re.fullmatch(r'(\d)-(\d)', inner)
                if range_match:
                    vals = [str(i) for i in range(int(range_match.group(1)),
                                                  int(range_match.group(2)) + 1)]
                else:
                    vals = [v.strip() for v in inner.split(",")]
                for v in vals:
                    new_results.append(s[:m.start()] + v + s[m.end():])
            results = new_results
        expanded.extend(results)
    return expanded


def make_signal(spec, mode, transport):
    """Create a signal object from a spec string, mode and transport."""
    if mode == "ptdata":
        return PtDataSignal(spec)
    # MDS mode: spec is "tree:signal" or just "signal" (default tree: efit01)
    if ":" in spec:
        tree, signal = spec.split(":", 1)
    else:
        tree, signal = "efit01", spec
    # MdsSignal has no treepath keyword; a plain path string in `location`
    # is used as the tree path, and 'remote://host' selects a server.
    location = transport["mds_location"]
    if transport["mds_treepath"] is not None:
        location = transport["mds_treepath"]
    return MdsSignal(signal, tree, location=location)


BEEGFS = "/mnt/beegfs/data/archives"
TRANSPORTS = {
    # Pelican/OSDF per-object reads: run under `fdp run`, which sets
    # PTDATA_JSON_INDEX_DIR and default_tree_path. Trees open in this process
    # through the mdsip-pelican thick client (location='pelican'); with no
    # location MdsSignal would prefer the fdp:// relay, so FDP_MDSIP_URL is
    # cleared too. The HTTP endpoint and ptserver chain are emptied so a miss
    # errors instead of being answered by another tier.
    "pelican": {"env": {"FDP_MDSIP_URL": None, "PTDATA_HTTP_ENDPOINTS": None,
                        "PTDATA_PTSERVERS": "none"},
                "mds_location": "pelican", "mds_treepath": None},
    # On-site servers: the ptserver chain on athena and the mdsip server on
    # atlas. The index and SYS_D3 are cleared so no other tier can answer.
    "onsite": {"env": {"FDP_STORE_ROOT": None, "default_tree_path": None,
                       "TOKSEARCH_MDS_DEFAULT": None, "PTDATA_HTTP_ENDPOINTS": None,
                       "PTDATA_JSON_INDEX_DIR": None, "SYS_D3": None,
                       "PTDATA_PTSERVERS": "athena.gat.com:PTSERVER"},
               "mds_location": "remote://atlas.gat.com", "mds_treepath": None},
    # Direct BeeGFS reads from a DTN: shotfiles under archives/ptdata/*/<shot/10>x/,
    # tree files under archives/mdsplus (diagnostic trees in shots/; code trees
    # such as EFIT in codes/ with a 10-digit zero-padded shot layout). The ptserver chain is emptied so a miss
    # fails instead of falling back to the network. The chain must be the
    # literal "none": an empty string resolves to the built-in athena default.
    "beegfs": {"env": {"FDP_STORE_ROOT": None, "default_tree_path": None,
                       "TOKSEARCH_MDS_DEFAULT": None, "PTDATA_HTTP_ENDPOINTS": None,
                       "PTDATA_JSON_INDEX_DIR": None, "PTDATA_PTSERVERS": "none",
                       "SYS_D3": ";".join(sorted(glob.glob(f"{BEEGFS}/ptdata/ptdata*")))},
               "mds_location": None,
               "mds_treepath": (f"{BEEGFS}/mdsplus/shots/~t/~f~e/~d~c;"
                     f"{BEEGFS}/mdsplus/codes/~t/~j~i/~h~g/~f~e/~d~c;"
                     f"{BEEGFS}/mdsplus/models/~t")},
    # The origin's exthandler services, run under `fdp run` for the token:
    # trees via the fdp:// mdsip relay (one mdsip process per connection) and
    # PTDATA via the HTTP point endpoint (one request per fetch, the origin
    # resolves the shotfile). Tree paths, the JSON index and the ptserver chain
    # are cleared so neither tree files nor index reads can answer instead.
    "fdp": {"env": {"default_tree_path": None, "TOKSEARCH_MDS_DEFAULT": None,
                    "FDP_STORE_ROOT": None, "PTDATA_JSON_INDEX_DIR": None, "PTDATA_PTSERVERS": "none",
                    "PTDATA_HTTP_ENDPOINTS": "https://fdp-d3d-origin.nationalresearchplatform.org:8443/fdp-d3d"},
            "mds_location": "fdp://fdp-d3d-origin.nationalresearchplatform.org:8443/mdsip",
            "mds_treepath": None},
}


def apply_transport(name, extra_unset=()):
    """Apply a transport's environment (set or pop) and verify the pops held.

    extra_unset: further variables to pop (per-tree path variables) for
    non-pelican transports. Exits if beegfs has no ptdata directories here.
    """
    t = TRANSPORTS[name]
    if name == "beegfs" and not t["env"]["SYS_D3"]:
        raise SystemExit("beegfs transport: no /mnt/beegfs/data/archives/ptdata/* "
                         "directories on this host")
    env = dict(t["env"])
    if name != "pelican":
        env.update({k: None for k in extra_unset})
    for k, v in env.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v
    for k, v in env.items():
        if v is None:
            if k in os.environ:
                raise RuntimeError(f"{k} re-entered the environment after the transport cleared it")
    return t


def pinned_environment(extra=()):
    """The parent's final value (None = unset) of every variable a transport touches."""
    keys = {k for t in TRANSPORTS.values() for k in t["env"]}
    keys |= {"FDP_MDSIP_URL", "PTDATA_JSON_INDEX_PATTERN", "PTDATA_PTSERVERS", *extra}
    return {k: os.environ.get(k) for k in sorted(keys)}


def build_pipeline(shots, signal_specs, mode, transport, pinned):
    """Build a pipeline that times each shot's fetch."""
    pipe = Pipeline(shots)

    # A worker process re-imports toksearch_d3d, whose fdp defaults are
    # setdefault()ed back into the cleared variables (the Pelican index, the
    # store root, the tree path); restore the parent's choice before fetching.
    @pipe.map
    def pin_environment(rec):
        for k, v in pinned.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v

    @pipe.map
    def start_timer(rec):
        rec["_t0"] = time.time()

    for spec in signal_specs:
        label = spec.replace("\\", "").replace(":", "_")
        pipe.fetch(label, make_signal(spec, mode, transport))

    @pipe.map
    def stop_timer(rec):
        rec["_elapsed"] = time.time() - rec["_t0"]
        rec["_ok"] = not bool(rec.errors)
        if rec.errors:
            rec["_error_msg"] = "; ".join(
                str(v) for v in rec.errors.values()
            )
        else:
            rec["_error_msg"] = ""

    pipe.keep(["_elapsed", "_ok", "_error_msg"])
    return pipe


def run_benchmark(shots, signal_specs, mode, num_workers, transport, pinned):
    """Run a single benchmark pass and return per-shot results."""
    pipe = build_pipeline(shots, signal_specs, mode, transport, pinned)

    t0 = time.time()
    if num_workers == 1:
        results = pipe.compute_serial()
    else:
        results = pipe.compute_multiprocessing(num_workers=num_workers)
    wall_time = time.time() - t0

    per_shot = []
    for rec in results:
        per_shot.append({
            "shot": rec.shot,
            "elapsed": rec.get("_elapsed", None),
            "ok": rec.get("_ok", False),
            "error_msg": rec.get("_error_msg", ""),
        })

    return wall_time, per_shot


def percentile(data, p):
    """Compute the p-th percentile of a sorted list."""
    if not data:
        return 0.0
    data = sorted(data)
    k = (len(data) - 1) * (p / 100.0)
    f = int(k)
    c = f + 1
    if c >= len(data):
        return data[f]
    return data[f] + (k - f) * (data[c] - data[f])


def summarize(wall_time, per_shot):
    """Compute summary statistics from a benchmark run."""
    nan = float("nan")
    ok_times = [s["elapsed"] for s in per_shot if s["ok"] and s["elapsed"] is not None]
    n_ok = sum(1 for s in per_shot if s["ok"])
    n_err = len(per_shot) - n_ok

    errors = {}
    for s in per_shot:
        if not s["ok"] and s["error_msg"]:
            msg = s["error_msg"][:120]
            errors[msg] = errors.get(msg, 0) + 1

    return {
        "wall_time": wall_time,
        "n_ok": n_ok,
        "n_err": n_err,
        "shots_per_sec": (n_ok / wall_time if wall_time > 0 else 0) if n_ok else nan,
        "avg": statistics.mean(ok_times) if ok_times else nan,
        "median": statistics.median(ok_times) if ok_times else nan,
        "p95": percentile(ok_times, 95) if ok_times else nan,
        "max": max(ok_times) if ok_times else nan,
        "errors": errors,
    }


def print_table(rows):
    """Print a formatted results table."""
    header = f"{'Workers':>7} | {'Wall(s)':>7} | {'OK':>4} | {'Err':>4} | {'Shots/s':>7} | {'Avg(s)':>6} | {'Med(s)':>6} | {'p95(s)':>6} | {'Max(s)':>6}"
    sep = "-" * len(header)
    print(header)
    print(sep)
    for r in rows:
        print(
            f"{r['workers']:>7} | {r['wall_time']:>7.1f} | {r['n_ok']:>4} | {r['n_err']:>4} | "
            f"{r['shots_per_sec']:>7.1f} | {r['avg']:>6.2f} | {r['median']:>6.2f} | "
            f"{r['p95']:>6.2f} | {r['max']:>6.2f}"
        )


STACK_PACKAGES = ("fdp-core", "fdp", "toksearch", "toksearch_d3d", "ptdata",
                  "mdsplus", "mdsip-fdp", "mdsip-pelican", "xrdcl-pelican-fdp", "libfdpio2")


def stack_versions():
    """Installed versions of the data-path packages, from the env's conda-meta."""
    found = {}
    for path in glob.glob(os.path.join(os.environ.get("CONDA_PREFIX", ""), "conda-meta", "*.json")):
        name, version, _build = os.path.basename(path)[:-5].rsplit("-", 2)
        if name in STACK_PACKAGES:
            found[name] = version
    return " ".join(f"{p}={found[p]}" for p in STACK_PACKAGES if p in found)


def write_csv(path, rows):
    """Write results to a CSV file."""
    fields = ["workers", "wall_time", "n_ok", "n_err", "shots_per_sec",
              "avg", "median", "p95", "max", "transport", "mode", "signals",
              "n_shots", "repeat", "host", "label", "timestamp", "stack",
              "store_snapshot"]
    with open(path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main():
    parser = argparse.ArgumentParser(
        description="Benchmark signal fetch concurrency against FDP origin"
    )
    parser.add_argument(
        "--mode", choices=["ptdata", "mds"], default="ptdata",
        help="Signal type: ptdata (default) or mds"
    )
    parser.add_argument(
        "--workers", default="1,2,4,8,16,32",
        help="Comma-separated worker counts to test (default: 1,2,4,8,16,32)"
    )
    parser.add_argument(
        "--shots", type=int, default=100,
        help="Number of shots to fetch per run (default: 100)"
    )
    parser.add_argument(
        "--start-shot", type=int, default=None,
        help="First shot number (default: 165920 for ptdata, 190000 for mds)"
    )
    parser.add_argument(
        "--signals", default=None,
        help="Comma-separated signals with optional bracket expansion "
             "(e.g. 'pcf[1-9][a,b]' expands to pcf1a,pcf1b,...,pcf9a,pcf9b). "
             "Default: 'ip' for ptdata, '\\psirz,\\ipmhd' for mds"
    )
    parser.add_argument(
        "--warmup", type=int, default=5,
        help="Number of warmup shots run serially once, before all repeats (default: 5)"
    )
    parser.add_argument(
        "--output", default=None,
        help="Path for CSV output (optional)"
    )
    parser.add_argument("--transport", choices=sorted(TRANSPORTS), default="pelican",
                        help="data path: pelican (default), onsite (athena/atlas), beegfs (DTN files) "
                             "or fdp (origin exthandler: fdp:// mdsip + HTTP point endpoint)")
    parser.add_argument("--repeats", type=int, default=1,
                        help="repeat the whole worker-count sweep this many times (default 1)")
    parser.add_argument("--label", default="", help="free text stored in every CSV row")
    parser.add_argument("--ptservers", default=None,
                        help="override PTDATA_PTSERVERS after the transport is applied (for controls)")
    parser.add_argument(
        "--index-dir", default=None, metavar="DIR",
        help="beegfs only: a local JSON index directory whose ext_location values "
             "point at the mount (rewrite_json_index.py), so a fetch opens one "
             "shotfile; without it ptdata opens every shotfile of the shot to find "
             "the pointname"
    )
    parser.add_argument(
        "--shot-list", default=None, metavar="FILE",
        help="File with one shot per line (blank lines and # comments ignored); "
             "replaces --shots/--start-shot"
    )
    args = parser.parse_args()
    if args.shot_list is not None and args.start_shot is not None:
        parser.error("--shot-list and --start-shot are mutually exclusive")

    # Apply mode-specific defaults
    if args.start_shot is None:
        args.start_shot = 190000 if args.mode == "mds" else 165920
    if args.signals is None:
        args.signals = r"\psirz,\ipmhd" if args.mode == "mds" else "ip"

    worker_counts = [int(x) for x in args.workers.split(",")]
    # Split on commas not inside brackets
    raw_specs = [s.strip() for s in re.split(r',(?![^\[]*\])', args.signals)]
    signal_specs = expand_signals(raw_specs)

    # Apply the transport before any PtData/MDSplus call and before workers
    # fork (the package defaults were set at import, so the pops stick).
    trees = ({spec.split(":", 1)[0] if ":" in spec else "efit01" for spec in signal_specs}
             if args.mode == "mds" else set())
    transport = apply_transport(args.transport, [f"{t}_path" for t in trees])
    if args.index_dir is not None:
        if args.transport != "beegfs":
            parser.error("--index-dir applies to the beegfs transport only")
        os.environ["PTDATA_JSON_INDEX_DIR"] = args.index_dir
        os.environ.pop("PTDATA_JSON_INDEX_PATTERN", None)  # DIR is the index itself, not a parent
    if args.ptservers is not None:
        os.environ["PTDATA_PTSERVERS"] = args.ptservers
    if args.shot_list is not None:
        shots = []
        with open(args.shot_list) as f:
            for lineno, line in enumerate(f, 1):
                line = line.split("#", 1)[0].strip()
                if not line:
                    continue
                try:
                    shots.append(int(line))
                except ValueError:
                    parser.error(f"{args.shot_list}:{lineno}: not a shot number: {line!r}")
        if not shots:
            parser.error(f"--shot-list {args.shot_list} contains no shots")
        shots_desc = f"{len(shots)} from {args.shot_list}"
        shot_range = f"{min(shots)}-{max(shots)}"
    else:
        shots = list(range(args.start_shot, args.start_shot + args.shots))
        shots_desc = str(args.shots)
        shot_range = f"{shots[0]}-{shots[-1]}"
    n_shots = len(shots)

    pinned = pinned_environment([f"{t}_path" for t in trees])
    stack = stack_versions()
    store_snapshot = os.environ.get("FDP_STORE_SNAPSHOT", "")
    print(f"=== FDP Concurrency Benchmark ({args.mode}) ===")
    print(f"Stack: {stack or '(no conda-meta found)'}")
    print(f"Shots: {shots_desc} ({shot_range})  Signals: {', '.join(signal_specs)}")
    print(f"Worker counts: {worker_counts}")
    print()

    # Warmup: run a few shots serially to prime caches
    if args.warmup > 0:
        warmup_shots = shots[:args.warmup]
        print(f"Warmup: {args.warmup} shots (serial)...", end=" ", flush=True)
        wt, _ = run_benchmark(warmup_shots, signal_specs, args.mode, num_workers=1,
                              transport=transport, pinned=pinned)
        print(f"done ({wt:.1f}s)")
        print()

    rows = []
    for rep in range(args.repeats):
        for nw in worker_counts:
            print(f"[repeat {rep + 1}/{args.repeats}] Running with {nw} worker(s)...", end=" ", flush=True)
            wall_time, per_shot = run_benchmark(shots, signal_specs, args.mode,
                                                num_workers=nw, transport=transport, pinned=pinned)
            s = summarize(wall_time, per_shot)
            s.update({
                "workers": nw, "transport": args.transport, "mode": args.mode,
                "signals": ",".join(signal_specs), "n_shots": n_shots,
                "repeat": rep, "host": socket.gethostname(), "label": args.label,
                "timestamp": datetime.datetime.now(datetime.timezone.utc).isoformat(),
                "stack": stack, "store_snapshot": store_snapshot,
            })
            rows.append(s)
            print(f"{wall_time:.1f}s  ({s['n_ok']} ok, {s['n_err']} err)")

            if s["errors"]:
                for msg, count in sorted(s["errors"].items(), key=lambda x: -x[1])[:3]:
                    print(f"  [{count}x] {msg}")

    print()
    print_table(rows)

    if args.output:
        write_csv(args.output, rows)
        print(f"\nCSV written to {args.output}")


if __name__ == "__main__":
    main()
