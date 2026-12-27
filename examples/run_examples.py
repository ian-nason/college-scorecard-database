#!/usr/bin/env python3
"""Run the example SQL files and compare them with expected-results/results.json.

  python examples/run_examples.py                     # both files, all threads
  python examples/run_examples.py --threads 1 ipeds-match
  python examples/run_examples.py --write             # replace the expected results

Each file runs unchanged in its own DuckDB session and attaches its own inputs
from Hugging Face. Only duckdb is required.
"""
import argparse
import json
from decimal import Decimal
from pathlib import Path

import duckdb

HERE = Path(__file__).resolve().parent
EXPECTED = HERE / "expected-results" / "results.json"
NAMES = ("ipeds-match", "degree-bridge")


def run_sql(sql, threads=None):
    """Result sets of every SELECT in sql, from one fresh session."""
    con = duckdb.connect(config={"threads": threads} if threads else {})
    out = []
    for stmt in con.extract_statements(sql):
        cur = con.execute(stmt)
        if stmt.type == duckdb.StatementType.SELECT:
            out.append({"columns": [d[0] for d in cur.description],
                        "rows": [[str(v) if isinstance(v, Decimal) else v for v in r]
                                 for r in cur.fetchall()]})
    con.close()
    return out


def same(a, b):
    """Exact comparison, except 1e-12 between floating-point values."""
    if isinstance(a, float) and isinstance(b, float):
        return abs(a - b) <= 1e-12
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(map(same, a, b))
    if isinstance(a, dict) and isinstance(b, dict):
        return a.keys() == b.keys() and all(same(a[k], b[k]) for k in a)
    return type(a) is type(b) and a == b


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("names", nargs="*", metavar="example", help=", ".join(NAMES))
    ap.add_argument("--threads", type=int)
    ap.add_argument("--write", action="store_true")
    args = ap.parse_args()
    expected = json.loads(EXPECTED.read_text())
    failed = []
    for name in args.names or NAMES:
        got = run_sql((HERE / f"{name}.sql").read_text(), args.threads)
        if args.write:
            expected[name] = got
        ok = same(got, expected[name])
        print(f"{name}: {len(got)} result sets, {'match' if ok else 'DIFFERENT'}")
        if not ok:
            failed.append(name)
    if args.write:
        EXPECTED.write_text(json.dumps(expected, indent=1, ensure_ascii=False) + "\n")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
