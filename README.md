# college-scorecard-database

Reproducible build of the **college-scorecard** datapond dataset: the U.S.
Department of Education [College Scorecard](https://collegescorecard.ed.gov/data/)
"Most Recent Cohorts" institution-level file (release of November 2, 2026)
and field-of-study file (release of October 15, 2026) as exact VARCHAR
snapshots, together with every sheet of the pinned
[data dictionary](https://collegescorecard.ed.gov/files/CollegeScorecardDataDictionary.xlsx)
(including the variable-level cohort / measurement-year maps) as verbatim
queryable tables.

Published artifact: https://huggingface.co/datasets/Nason/college-scorecard-database

## Contract

- Every source column is an exact VARCHAR copy under its source name.
  `UNITID`, `OPEID`, `OPEID6`, `CIPCODE` (4-digit CIP) and `CREDLEV` stay
  TEXT with leading zeros.
- The files' suppression / missing tokens — `PS` (privacy suppressed) and
  `NA` (not available); these editions carry no other token and no empty
  cell — are preserved byte-for-byte and are **never** converted to SQL
  NULL. `TRY_CAST(col AS DOUBLE)` is NULL exactly on token values, so typed
  use is always lossless against the verbatim column.
- Row locators: every data row carries `source_line` (1-based physical line
  in the official CSV on which the record starts; header = line 1) and
  `source_file`.
- Program-row identity: `field_of_study` is keyed on
  (`UNITID`, `OPEID6`, `CIPCODE`, `CREDLEV`). `UNITID x CIPCODE x CREDLEV`
  alone collapses 4,712 rows in this edition. The build **fails** if a
  future edition collides on the four-part key — rows are never deduplicated.
- Archive metadata (`__MACOSX/...`) is excluded; nothing else is dropped.
- Every shipped data column appears in the shipped dictionary tables; four
  institution columns differ from their dictionary spelling by letter case
  only (`D150_4_AIANOLD`, `D150_4_HISPOLD`, `D150_L4_AIANOLD`,
  `D150_L4_HISPOLD` — dictionary spells the suffix `Old`).

## Layout

- `plan.json` — frozen source pins (URL, sha256, bytes, Last-Modified,
  retrieval instant) and the dated controls of these editions. A newer
  edition must be re-profiled and the plan re-frozen; counts are never
  forced onto a new vintage.
- `sources/` — the committed build inputs: the two extracted CSV members
  re-compressed as `.csv.gz` (member sha256 pinned to the official ZIP
  contents) and the dictionary workbook, byte-identical to the official file.
- `build_database.py` — the build: two independent CSV readers
  (python `csv` + DuckDB) with order-free cell-multiset equality, verbatim
  dictionary-sheet loading, fail-closed gates, `_metadata`/`_columns`,
  `DICTIONARY.md` export and a construction receipt.
- `tools/fetch_sources.py` — re-fetch and verify the pinned officials.
- `tests/` — pytest: plan/pin integrity, fixture ingest behavior (tokens,
  leading zeros, embedded newlines, ragged/identity/row-count rejection),
  the key-collision gate, and built-database controls.
- `examples/` — tested linkage examples (IPEDS directory match; CIP4 degree
  bridge) with expected results and explicit resolution limits.
- `evidence/` — build receipt, release manifest, reader/remote verification.

## Build

```bash
python build_database.py --workdir /path/to/scratch
python -m pytest tests/ -q
```

Working set: ~300 MB of extracted CSV plus the ~0.3 GB database.

## Rights

U.S. government work (public domain):
[usa.gov/government-works](https://www.usa.gov/government-works).
Data: U.S. Department of Education, College Scorecard. This repository
redistributes the official files unmodified (bit-for-bit members of the
pinned downloads) with their complete dictionary.
