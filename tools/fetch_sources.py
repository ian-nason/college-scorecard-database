#!/usr/bin/env python3
"""Re-fetch and verify the pinned official sources (reproducibility tool).

Downloads the three pinned files into --downloads (plain requests, no
identification changes), verifies sha256/bytes against plan.json, extracts
the ZIP members (excluding archive metadata such as __MACOSX), verifies the
member hashes, and re-writes the committed sources/ *.csv.gz + xlsx.

A changed hash means a NEW EDITION or an in-place revision: stop, re-profile,
and re-freeze plan.json from the new files. Never force the old counts.

Usage: python tools/fetch_sources.py --downloads DIR [--write-sources]
"""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import shutil
import sys
import urllib.request
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
PLAN = json.loads((REPO / "plan.json").read_text(encoding="utf-8"))


def sha256_path(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--downloads", type=Path, required=True,
                    help="empty directory for the untrusted downloads")
    ap.add_argument("--write-sources", action="store_true",
                    help="rewrite the committed sources/ inputs after verification")
    args = ap.parse_args()
    args.downloads.mkdir(parents=True, exist_ok=True)
    ok = True
    extracted: dict[str, Path] = {}
    for key, src in PLAN["downloads"].items():
        url = src["url"]
        dest = args.downloads / url.rsplit("/", 1)[1]
        print(f"GET {url}")
        with urllib.request.urlopen(url, timeout=120) as r, open(dest, "wb") as f:
            shutil.copyfileobj(r, f)
        digest, size = sha256_path(dest), dest.stat().st_size
        match = digest == src["sha256"] and size == src["bytes"]
        print(f"  {dest.name}: {size} bytes, sha256 {digest[:16]}... "
              f"{'MATCHES pin' if match else 'DIFFERS FROM PIN - new edition/revision; re-freeze plan.json'}")
        ok &= match
        if dest.suffix == ".zip" and match:
            with zipfile.ZipFile(dest) as z:
                member = src["member"]
                out = args.downloads / member
                with z.open(member) as m, open(out, "wb") as f:
                    shutil.copyfileobj(m, f)
                skipped = [n for n in z.namelist() if n != member]
                if skipped:
                    print(f"  archive metadata excluded: {skipped}")
            mdigest = sha256_path(out)
            mok = mdigest == src["member_sha256"] and out.stat().st_size == src["member_bytes"]
            print(f"  member {member}: {'MATCHES pin' if mok else 'DIFFERS FROM PIN'}")
            ok &= mok
            extracted[key] = out
    if ok and args.write_sources:
        pairs = [("institution_zip", "most_recent_cohorts_institution.csv.gz"),
                 ("field_of_study_zip", "most_recent_cohorts_field_of_study.csv.gz")]
        for key, gz_name in pairs:
            gz_path = REPO / "sources" / gz_name
            with open(extracted[key], "rb") as src_f, gzip.open(gz_path, "wb", compresslevel=9) as dst:
                shutil.copyfileobj(src_f, dst)
            print(f"  wrote {gz_path}")
        shutil.copy2(args.downloads / "CollegeScorecardDataDictionary.xlsx",
                     REPO / "sources" / "CollegeScorecardDataDictionary.xlsx")
    print("ALL PINS MATCH" if ok else "PIN MISMATCH (see above)")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
