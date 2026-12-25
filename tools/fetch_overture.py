#!/usr/bin/env python3
"""
tools/fetch_overture.py - Refresh the Chennai places file used for map pins.

Downloads named places around Chennai from Overture Maps (no account needed)
into backend/data/overture_chennai.csv.gz. Run every few months:

    pip install duckdb
    python tools/fetch_overture.py 2026-12-16.0

Release names: https://docs.overturemaps.org/release/latest/
"""
import csv
import gzip
import sys
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT_DIR))

from backend.overture import MIN_CONFIDENCE, PLACES_FILE  # noqa: E402
from backend.scrapers import CHENNAI_BOX  # noqa: E402


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 1
    import duckdb

    db = duckdb.connect()
    db.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    source = f"s3://overturemaps-us-west-2/release/{sys.argv[1]}/theme=places/type=place/*"
    rows = db.execute(
        f"""SELECT names.primary, round(bbox.ymin, 5), round(bbox.xmin, 5)
            FROM read_parquet('{source}', hive_partitioning=1)
            WHERE bbox.ymin BETWEEN ? AND ? AND bbox.xmin BETWEEN ? AND ?
              AND names.primary IS NOT NULL AND confidence >= ?
            ORDER BY 1, 2, 3""",
        [*CHENNAI_BOX["lat"], *CHENNAI_BOX["lng"], MIN_CONFIDENCE],
    ).fetchall()
    if len(rows) < 1000:
        print(f"Only {len(rows)} places came back; keeping the old file.")
        return 1
    PLACES_FILE.parent.mkdir(exist_ok=True)
    with gzip.open(PLACES_FILE, "wt", encoding="utf-8", newline="") as out:
        csv.writer(out).writerows(rows)
    print(f"Saved {len(rows)} places to {PLACES_FILE}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
