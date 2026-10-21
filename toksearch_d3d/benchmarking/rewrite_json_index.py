"""Copy a shot list's per-shot JSON index files with their ext_location
prefix rewritten, so a host that mounts the archive resolves pointnames
through the index (one shotfile open per fetch) instead of ptdata's tier-2
walk, which opens every shotfile of the shot to find the pointname.

python rewrite_json_index.py --src INDEX_DIR --dst LOCAL_DIR --shot-list FILE \
    --from-prefix pelican://osg-htc.org:443/fdp-d3d/archives \
    --to-prefix /mnt/beegfs/data/archives

The layout <dir>/<shot//100>/<shot>.json is kept, so LOCAL_DIR can be
passed as PTDATA_JSON_INDEX_DIR (bench_concurrency.py --index-dir).
"""
import argparse
import json
from pathlib import Path


def main():
    p = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    p.add_argument("--src", required=True, help="index directory to read")
    p.add_argument("--dst", required=True, help="directory to write")
    p.add_argument("--shot-list", required=True, help="one shot per line; # comments ignored")
    p.add_argument("--from-prefix", required=True)
    p.add_argument("--to-prefix", required=True)
    args = p.parse_args()

    shots = []
    for line in Path(args.shot_list).read_text().splitlines():
        line = line.split("#", 1)[0].strip()
        if line:
            shots.append(int(line))

    missing, rewritten, foreign = [], 0, 0
    for shot in shots:
        rel = Path(str(shot // 100)) / f"{shot}.json"
        src = Path(args.src) / rel
        if not src.exists():
            missing.append(shot)
            continue
        doc = json.loads(src.read_text())
        for ext, loc in doc["ext_location"].items():
            if loc.startswith(args.from_prefix):
                doc["ext_location"][ext] = args.to_prefix + loc[len(args.from_prefix):]
                rewritten += 1
            else:
                foreign += 1
        dst = Path(args.dst) / rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(json.dumps(doc))
    print(f"{len(shots) - len(missing)} of {len(shots)} shots copied to {args.dst}; "
          f"{rewritten} locations rewritten, {foreign} left as they were")
    if missing:
        print(f"no index file for {len(missing)} shots: {missing[:10]}{' ...' if len(missing) > 10 else ''}")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
