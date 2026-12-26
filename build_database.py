#!/usr/bin/env python3
"""Build the college-scorecard DuckDB database.

Scope (frozen in ``plan.json``):

* ``institution`` - U.S. Department of Education **College Scorecard,
  Most Recent Cohorts, Institution-level** file (November 2, 2026 release),
  exact VARCHAR copy of all 3,379 source columns, one row per UNITID, plus
  two provenance columns: ``source_line`` (the 1-based physical line in the
  source CSV on which the record starts; the header is line 1) and
  ``source_file`` (the ZIP member name).
* ``field_of_study`` - **Most Recent Cohorts, Field of Study** file
  (October 15, 2026 release), exact VARCHAR copy of all 230 source columns,
  one row per (UNITID, OPEID6, CIPCODE, CREDLEV), same provenance columns.
* Dictionary tables - every sheet of the pinned
  ``CollegeScorecardDataDictionary.xlsx`` (collegescorecard.ed.gov/files,
  modified 2026-12-09) as verbatim VARCHAR tables with a ``sheet_row``
  locator: ``institution_dictionary``, ``institution_cohort_map``,
  ``institution_cohort_map_most_recent``, ``field_of_study_dictionary``,
  ``field_of_study_cohort_map``, ``dictionary_glossary``,
  ``dictionary_changelog``, ``dictionary_readme``.
* ``sources`` - the pinned official downloads (URL, SHA-256, bytes,
  Last-Modified, retrieval instant, extracted-member identity).

Faithful-copy rules (the datapond contract): every source column stays
VARCHAR under its exact source name; the file's missing/suppression tokens
(``PS`` = privacy suppressed, ``NA`` = not available; these editions carry
no other token and no empty cell) are kept verbatim, byte for byte, never
coerced to SQL NULL; blanks load as ``''`` (never NULL); UNITID / OPEID / OPEID6 /
CIPCODE / CREDLEV stay TEXT with leading zeros; archive metadata
(``__MACOSX``) is excluded. No numeric typing is applied to any source
column, so suppression can never be confused with a number: cast on use
(``TRY_CAST(x AS DOUBLE)`` is NULL exactly on the token values).

Gates (fail closed, see ``run_checks``): pinned source identity; two
independent readers (python csv vs DuckDB CSV) agree cell-for-cell
(order-free multiset SHA-256); zero SQL NULLs in source columns; UNITID
unique in ``institution``; the **key-collision gate** - (UNITID, OPEID6,
CIPCODE, CREDLEV) must be unique in ``field_of_study``; a future edition
that collides FAILS the build (row identity is preserved, never deduped);
every shipped data column appears in its dictionary table (the four known
case-only spellings are pinned in the plan); frozen dated controls of this
edition re-asserted.

Usage:
  python build_database.py --workdir WORK [--sources DIR]
"""

from __future__ import annotations

import argparse
import csv
import datetime as dt
import gzip
import hashlib
import json
from pathlib import Path

import duckdb
from datapond_build import (Checker, build_columns_table, connect,
                            ensure_metadata, export_dictionary,
                            physical_inventory)
from datapond_build.publish import detect_build_provenance

REPO = Path(__file__).resolve().parent
PLAN = json.loads((REPO / "plan.json").read_text(encoding="utf-8"))
DB_NAME = "college-scorecard.duckdb"

csv.field_size_limit(10**8)

ID_HINTS = {
    "UNITID": "IPEDS unit identifier (TEXT); joins ipeds-db base.hd.unitid (cast that side to VARCHAR); 'NULL' token where the program file has no numeric UNITID",
    "OPEID": "8-digit Office of Postsecondary Education ID (TEXT, leading zeros)",
    "OPEID6": "6-digit OPE ID root (TEXT, leading zeros); campuses of one reporting group share it",
    "CIPCODE": "4-digit CIP 2020 code (TEXT, leading zeros). CIP4 is a BROADER grouping than the 6-digit CIP used by IPEDS completions and the NCES CIP-SOC crosswalk: compare at the 4-digit prefix only",
    "CREDLEV": "credential level code (TEXT, 1-8); part of the program key",
    "source_line": "1-based physical line number in the source CSV on which this record starts (header = line 1); exact row locator",
    "source_file": "source ZIP member name; joins sources.member",
    "sheet_row": "1-based Excel row in the pinned dictionary workbook sheet (header rows included); exact row locator",
    "VARIABLE NAME": "College Scorecard variable name; matches institution/field_of_study column names (four institution variables differ in case only: plan controls.known_case_only_dictionary_spellings)",
}


def sha256_path(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def multiset_digest(rows) -> str:
    """Order-free digest of a row multiset: XOR of per-row SHA-256."""
    acc = bytearray(32)
    for row in rows:
        h = hashlib.sha256("\x1f".join(row).encode("utf-8")).digest()
        for i in range(32):
            acc[i] ^= h[i]
    return bytes(acc).hex()


def quote(ident: str) -> str:
    return '"' + ident.replace('"', '""') + '"'


def decompress(gz: Path, out: Path, want_sha: str) -> None:
    h = hashlib.sha256()
    with gzip.open(gz, "rb") as src, open(out, "wb") as dst:
        for chunk in iter(lambda: src.read(1 << 20), b""):
            h.update(chunk)
            dst.write(chunk)
    if h.hexdigest() != want_sha:
        raise SystemExit(f"{gz.name}: extracted member sha256 {h.hexdigest()} != plan {want_sha}")


def load_csv_table(con, table: str, member_csv: Path, member_name: str,
                   expect_cols: int, expect_rows: int, workdir: Path) -> list[str]:
    """Load one source CSV as an exact VARCHAR table + source_line/source_file.

    Two independent readers: python csv (captures the physical start line of
    every record and the row multiset digest) and DuckDB's CSV reader (the
    actual load, positional names, force_not_null). The loaded table must
    reproduce the python reader's cells exactly (order-free multiset digest).
    """
    aug = workdir / (table + ".with_line.csv")
    py_rows = 0
    header: list[str] = []
    acc = bytearray(32)
    with open(member_csv, newline="", encoding="utf-8-sig") as fh, \
         open(aug, "w", newline="", encoding="utf-8") as out:
        rd = csv.reader(fh)
        wr = csv.writer(out)
        header = next(rd)
        if len(header) != expect_cols:
            raise SystemExit(f"{table}: {len(header)} header fields != plan {expect_cols}")
        if len(set(header)) != len(header):
            raise SystemExit(f"{table}: duplicate source column names")
        wr.writerow(["__source_line__"] + header)
        start_line = rd.line_num + 1  # header consumed; next record starts here
        for row in rd:
            if len(row) != expect_cols:
                raise SystemExit(f"{table}: ragged record {py_rows + 1} ({len(row)} fields)")
            h = hashlib.sha256("\x1f".join(row).encode("utf-8")).digest()
            for i in range(32):
                acc[i] ^= h[i]
            wr.writerow([str(start_line)] + row)
            py_rows += 1
            start_line = rd.line_num + 1
    py_digest = bytes(acc).hex()
    if py_rows != expect_rows:
        raise SystemExit(f"{table}: python reader rows {py_rows} != plan {expect_rows}")

    names = ["l0"] + [f"c{i}" for i in range(expect_cols)]
    scan = (f"read_csv({str(aug)!r}, header=false, skip=1, all_varchar=true, "
            f"delim=',', quote='\"', escape='\"', strict_mode=true, sample_size=-1, "
            f"names=[{', '.join(repr(n) for n in names)}], "
            f"force_not_null=[{', '.join(repr(n) for n in names)}])")
    sel = ", ".join(f"{n} AS {quote(c)}" for n, c in zip(names[1:], header))
    con.execute(f"DROP TABLE IF EXISTS {quote(table)}")
    con.execute(f"CREATE TABLE {quote(table)} AS SELECT {sel}, "
                f"CAST(l0 AS BIGINT) AS source_line, {member_name!r} AS source_file FROM {scan}")
    aug.unlink()

    got = con.execute(f"SELECT count(*) FROM {quote(table)}").fetchone()[0]
    if got != expect_rows:
        raise SystemExit(f"{table}: duckdb rows {got} != plan {expect_rows}")
    collist = ", ".join(quote(c) for c in header)
    cur = con.cursor()
    cur.execute(f"SELECT {collist} FROM {quote(table)}")
    acc_db = bytearray(32)
    while True:
        batch = cur.fetchmany(4096)
        if not batch:
            break
        for r in batch:
            if any(c is None for c in r):
                raise SystemExit(f"{table}: NULL cell from DuckDB CSV load")
            h = hashlib.sha256("\x1f".join(r).encode("utf-8")).digest()
            for i in range(32):
                acc_db[i] ^= h[i]
    cur.close()
    db_digest = bytes(acc_db).hex()
    if db_digest != py_digest:
        raise SystemExit(f"{table}: cross-reader multiset mismatch")
    dup_line = con.execute(f"SELECT count(*) - count(distinct source_line) FROM {quote(table)}").fetchone()[0]
    if dup_line:
        raise SystemExit(f"{table}: duplicate source_line locators")
    print(f"  {table}: {got:,} rows x {expect_cols} source columns; cross-reader digest OK")
    return header


SHEET_TABLES = {
    "README": "dictionary_readme",
    "ChangeLog": "dictionary_changelog",
    "Glossary": "dictionary_glossary",
    "Institution_Data_Dictionary": "institution_dictionary",
    "Institution_Cohort_Map": "institution_cohort_map",
    "Most_Recent_Inst_Cohort_Map": "institution_cohort_map_most_recent",
    "FieldOfStudy_Data_Dictionary": "field_of_study_dictionary",
    "FieldOfStudy_Cohort_Map": "field_of_study_cohort_map",
}


def cell_text(v) -> str:
    """Verbatim cell text: strings byte-for-byte; dates/times ISO; None ''."""
    if v is None:
        return ""
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ") if (v.hour or v.minute or v.second) else v.date().isoformat()
    if isinstance(v, float) and v.is_integer():
        return str(int(v))
    return str(v)


def load_dictionary(con, xlsx: Path) -> dict[str, int]:
    from openpyxl import load_workbook
    wb = load_workbook(xlsx, read_only=True)
    if [ws.title for ws in wb.worksheets] != list(SHEET_TABLES):
        raise SystemExit(f"dictionary workbook sheets changed: {[ws.title for ws in wb.worksheets]}")
    counts: dict[str, int] = {}
    for sheet, table in SHEET_TABLES.items():
        ws = wb[sheet]
        ws.reset_dimensions()
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if sheet == "README":
            # free-text sheet: one VARCHAR column per used column, verbatim lines
            width = max((len(r) for r in rows), default=1)
            used = [i for i in range(width) if any(i < len(r) and r[i] not in (None, "") for r in rows)]
            cols = [f"col_{i+1}" for i in used]
            data = [[cell_text(r[i]) if i < len(r) else "" for i in used] for r in rows]
            header_rows = 0
        else:
            raw_header = rows[0]
            used = [i for i, h in enumerate(raw_header) if h not in (None, "")]
            dropped = [i for i in range(len(raw_header)) if i not in used]
            for i in dropped:  # a dropped column must be entirely empty
                if any(i < len(r) and r[i] not in (None, "") for r in rows[1:]):
                    raise SystemExit(f"{sheet}: unnamed column {i} carries data")
            cols = [str(raw_header[i]).strip() for i in used]
            if len(set(cols)) != len(cols):
                raise SystemExit(f"{sheet}: duplicate header names {cols}")
            data = [[cell_text(r[i]) if i < len(r) else "" for i in used] for r in rows[1:]]
            header_rows = 1
        con.execute(f"DROP TABLE IF EXISTS {quote(table)}")
        decl = ", ".join(f"{quote(c)} VARCHAR" for c in cols) + ", sheet_row BIGINT"
        con.execute(f"CREATE TABLE {quote(table)} ({decl})")
        ph = ", ".join(["?"] * (len(cols) + 1))
        con.executemany(f"INSERT INTO {quote(table)} VALUES ({ph})",
                        [row + [i + 1 + header_rows] for i, row in enumerate(data)])
        counts[table] = len(data)
        print(f"  {table}: {len(data):,} rows x {len(cols)} columns (sheet '{sheet}')")
    return counts


def build_sources_table(con) -> None:
    con.execute("DROP TABLE IF EXISTS sources")
    con.execute("""CREATE TABLE sources (
        name VARCHAR, url VARCHAR, sha256 VARCHAR, bytes BIGINT,
        last_modified VARCHAR, retrieved_utc VARCHAR,
        member VARCHAR, member_sha256 VARCHAR, member_bytes BIGINT,
        edition VARCHAR, loads_tables VARCHAR)""")
    d = PLAN["downloads"]
    rows = [
        ("institution zip", d["institution_zip"], "Most Recent Cohorts Institution 11022026 (release of November 2, 2026)", "institution"),
        ("field-of-study zip", d["field_of_study_zip"], "Most Recent Cohorts Field of Study 10152026 (release of October 15, 2026)", "field_of_study"),
        ("data dictionary xlsx", d["dictionary_xlsx"], "CollegeScorecardDataDictionary.xlsx (dictionary README: 'Released October 15, 2026'; file modified 2026-12-09)", ",".join(sorted(SHEET_TABLES.values()))),
    ]
    for name, src, edition, tables in rows:
        con.execute("INSERT INTO sources VALUES (?,?,?,?,?,?,?,?,?,?,?)", [
            name, src["url"], src["sha256"], src["bytes"], src["last_modified"],
            src["retrieved_utc"], src.get("member"), src.get("member_sha256"),
            src.get("member_bytes"), edition, tables])


def token_profile(con, table: str, col: str) -> dict[str, int]:
    rows = con.execute(
        f"SELECT CASE WHEN TRY_CAST({quote(col)} AS DOUBLE) IS NOT NULL THEN 'numeric' "
        f"ELSE {quote(col)} END v, count(*) FROM {quote(table)} GROUP BY 1").fetchall()
    return {k: n for k, n in rows}


def run_checks(con, inst_header: list[str], fos_header: list[str],
               sheet_counts: dict[str, int]) -> Checker:
    C = PLAN["controls"]
    ck = Checker("college-scorecard gates")
    ci, cf = C["institution"], C["field_of_study"]

    # --- structural gates (apply to EVERY edition) ---
    ck.query(con, "institution UNITID unique",
             "SELECT count(*) - count(distinct UNITID) FROM institution", lambda v: v == 0)
    ck.query(con, "KEY-COLLISION GATE: field_of_study (UNITID, OPEID6, CIPCODE, CREDLEV) unique",
             "SELECT count(*) - count(distinct (UNITID, OPEID6, CIPCODE, CREDLEV)) FROM field_of_study",
             lambda v: v == 0)
    # dictionary coverage: every shipped source column is a dictionary variable
    case_map = C["known_case_only_dictionary_spellings"]
    inst_vars = {r[0] for r in con.execute(
        'SELECT DISTINCT "VARIABLE NAME" FROM institution_dictionary WHERE "VARIABLE NAME" <> \'\'').fetchall()}
    missing = [c for c in inst_header if c not in inst_vars and case_map.get(c) not in inst_vars]
    ck.check("every institution column in institution_dictionary", not missing,
             f"{len(inst_header)} columns; missing: {missing[:5]}")
    case_only = sorted(c for c in inst_header if c not in inst_vars)
    ck.check("case-only dictionary spellings exactly as pinned",
             case_only == sorted(case_map), str(case_only))
    map_vars = {r[0] for r in con.execute(
        "SELECT DISTINCT variable FROM institution_cohort_map_most_recent WHERE variable <> ''").fetchall()}
    ck.check("every institution column in most-recent cohort map",
             all(c in map_vars for c in inst_header), f"{len(map_vars)} map variables")
    fos_vars = {r[0] for r in con.execute(
        'SELECT DISTINCT "VARIABLE NAME" FROM field_of_study_dictionary WHERE "VARIABLE NAME" <> \'\'').fetchall()}
    ck.check("every field_of_study column in field_of_study_dictionary",
             all(c in fos_vars for c in fos_header), f"{len(fos_vars)} dictionary variables")
    fmap_vars = {r[0] for r in con.execute(
        'SELECT DISTINCT "Variable Name" FROM field_of_study_cohort_map WHERE "Variable Name" <> \'\'').fetchall()}
    ck.check("every field_of_study column in field-of-study cohort map",
             all(c in fmap_vars for c in fos_header), f"{len(fmap_vars)} map variables")

    # --- dated controls of the pinned editions (re-freeze for a new vintage) ---
    ck.check("institution columns", len(inst_header) == ci["columns"], str(len(inst_header)))
    ck.query(con, "institution rows", "SELECT count(*) FROM institution", lambda v: v == ci["rows"])
    ck.query(con, "institution OPEID6 groups", "SELECT count(distinct OPEID6) FROM institution",
             lambda v: v == ci["opeid6_groups"])
    ck.query(con, "institution multi-unit OPEID6 groups",
             "SELECT count(*) FROM (SELECT OPEID6 FROM institution GROUP BY 1 HAVING count(distinct UNITID) > 1)",
             lambda v: v == ci["multi_unit_opeid6_groups"])
    ck.check("MD_EARN_WNE_P10 numeric/PS/NA profile",
             token_profile(con, "institution", "MD_EARN_WNE_P10") == ci["md_earn_wne_p10"],
             str(ci["md_earn_wne_p10"]))
    ck.check("field_of_study columns", len(fos_header) == cf["columns"], str(len(fos_header)))
    ck.query(con, "field_of_study rows", "SELECT count(*) FROM field_of_study", lambda v: v == cf["rows"])
    ck.query(con, "field_of_study rows without numeric UNITID",
             "SELECT count(*) FROM field_of_study WHERE TRY_CAST(UNITID AS BIGINT) IS NULL",
             lambda v: v == cf["non_numeric_unitid_rows"])
    ck.query(con, "field_of_study distinct OPEID6", "SELECT count(distinct OPEID6) FROM field_of_study",
             lambda v: v == cf["opeid6_distinct"])
    ck.query(con, "rows collapsed by (UNITID, CIPCODE, CREDLEV) alone - dated control, NOT deduped",
             "SELECT count(*) - count(distinct (UNITID, CIPCODE, CREDLEV)) FROM field_of_study",
             lambda v: v == cf["key3_unitid_cip_credlev_excess_rows"])
    ck.check("EARN_MDN_HI_1YR numeric/PS/NA profile",
             token_profile(con, "field_of_study", "EARN_MDN_HI_1YR") == cf["earn_mdn_hi_1yr"],
             str(cf["earn_mdn_hi_1yr"]))
    for table, want in C["dictionary_sheets"].items():
        got = sheet_counts[SHEET_TABLES[table]]
        ck.check(f"dictionary sheet rows: {table}", got == want, f"{got} vs {want}")
    ck.query(con, "sources table pins 3 downloads", "SELECT count(*) FROM sources", lambda v: v == 3)
    return ck


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--workdir", type=Path, required=True)
    ap.add_argument("--sources", type=Path, default=REPO / "sources")
    args = ap.parse_args()
    work = args.workdir
    work.mkdir(parents=True, exist_ok=True)
    started = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    cs = PLAN["committed_sources"]
    for name, meta in cs.items():
        p = args.sources / name
        digest, size = sha256_path(p), p.stat().st_size
        want = meta.get("gz_sha256") or meta["sha256"]
        want_b = meta.get("gz_bytes") or meta["bytes"]
        if digest != want or size != want_b:
            raise SystemExit(f"{name}: committed source identity mismatch ({digest}, {size})")
    print("Committed source identities match plan.")

    inst_csv = work / "institution.csv"
    fos_csv = work / "field_of_study.csv"
    decompress(args.sources / "most_recent_cohorts_institution.csv.gz", inst_csv,
               PLAN["downloads"]["institution_zip"]["member_sha256"])
    decompress(args.sources / "most_recent_cohorts_field_of_study.csv.gz", fos_csv,
               PLAN["downloads"]["field_of_study_zip"]["member_sha256"])

    db_path = work / DB_NAME
    if db_path.exists():
        db_path.unlink()
    con = connect(db_path)

    print("Loading CSV snapshots (two independent readers):")
    inst_header = load_csv_table(con, "institution", inst_csv,
                                 PLAN["downloads"]["institution_zip"]["member"],
                                 PLAN["controls"]["institution"]["columns"],
                                 PLAN["controls"]["institution"]["rows"], work)
    fos_header = load_csv_table(con, "field_of_study", fos_csv,
                                PLAN["downloads"]["field_of_study_zip"]["member"],
                                PLAN["controls"]["field_of_study"]["columns"],
                                PLAN["controls"]["field_of_study"]["rows"], work)
    inst_csv.unlink()
    fos_csv.unlink()

    print("Loading dictionary workbook sheets:")
    sheet_counts = load_dictionary(con, args.sources / "CollegeScorecardDataDictionary.xlsx")
    build_sources_table(con)

    ck = run_checks(con, inst_header, fos_header, sheet_counts)
    ck.report()
    ck.exit_if_failed()

    descriptions = {
        "institution": "College Scorecard Most Recent Cohorts, institution-level file (release of November 2, 2026): exact VARCHAR copy of all 3,379 source columns, one row per UNITID, with source_line/source_file locators. Suppression/missing tokens PS and NA are verbatim text, never SQL NULL; cast on use.",
        "field_of_study": "College Scorecard Most Recent Cohorts, field-of-study file (release of October 15, 2026): exact VARCHAR copy of all 230 source columns, one row per (UNITID, OPEID6, CIPCODE, CREDLEV), with source_line/source_file locators. CIPCODE is 4-digit CIP; tokens PS/NA verbatim (5,573 rows have UNITID='NA').",
        "institution_dictionary": "Institution_Data_Dictionary sheet of the pinned data dictionary, verbatim: variable names, labels, dev-friendly names, value/label enumerations, sources and notes, with sheet_row locator.",
        "institution_cohort_map": "Institution_Cohort_Map sheet, verbatim: for every institution variable, the cohort / measurement years in each historical merged file (wide, one column per merged year).",
        "institution_cohort_map_most_recent": "Most_Recent_Inst_Cohort_Map sheet, verbatim: for every variable of the shipped institution table, the cohort / measurement year it carries in the Most Recent Cohorts institution file and the merged file it is drawn from.",
        "field_of_study_dictionary": "FieldOfStudy_Data_Dictionary sheet, verbatim: variable names, labels, value/label enumerations, sources and notes for the field-of-study file, with sheet_row locator.",
        "field_of_study_cohort_map": "FieldOfStudy_Cohort_Map sheet, verbatim: for every field-of-study variable, the pooled cohort years in each annual file and in the most-recent file.",
        "dictionary_glossary": "Glossary sheet of the data dictionary, verbatim.",
        "dictionary_changelog": "ChangeLog sheet of the data dictionary, verbatim (agency-maintained change history of the dictionary workbook).",
        "dictionary_readme": "README sheet of the data dictionary, verbatim text lines (carries the dictionary release note).",
        "sources": "Pinned official source files: URL, SHA-256, bytes, Last-Modified, retrieval instant, extracted ZIP member identity, edition label and the tables each file loads.",
    }
    ensure_metadata(con, descriptions=descriptions,
                    source_url=PLAN["release_page"],
                    license="Public domain (U.S. government work)", replace=True)
    con.execute("UPDATE _metadata SET source_url = ? WHERE table_name IN ('institution')",
                [PLAN["downloads"]["institution_zip"]["url"]])
    con.execute("UPDATE _metadata SET source_url = ? WHERE table_name = 'field_of_study'",
                [PLAN["downloads"]["field_of_study_zip"]["url"]])
    con.execute("UPDATE _metadata SET source_url = ? WHERE table_name LIKE '%dictionary%' OR table_name LIKE '%cohort_map%'",
                [PLAN["downloads"]["dictionary_xlsx"]["url"]])
    print("Building _columns (3,615 columns across 12 tables; batched stats):")
    build_columns_table(con, join_hints=ID_HINTS, quiet=True)
    # Outputs go to the WORKDIR, never into the repo: the 0.1.9 provenance
    # gate publishes from the exact committed tree that built the artifact
    # (clean, receipt commit == HEAD). DICTIONARY.md and the receipt are
    # copied into the repo and committed AFTER publication.
    export_dictionary(
        con, work / "DICTIONARY.md",
        title="college-scorecard Data Dictionary",
        intro=[
            "U.S. Department of Education College Scorecard: Most Recent Cohorts institution-level",
            "(November 2, 2026 release) and field-of-study (October 15, 2026 release) snapshots,",
            "with the complete pinned agency data dictionary (including variable-level cohort /",
            "measurement-year maps) as queryable tables.",
            "",
            "Every source column is VARCHAR, byte-for-byte. Missing / suppression tokens are the",
            "file's own: 'PS' (privacy-suppressed small cell) and 'NA' (not available / not",
            "applicable); these editions carry no other token and no empty cell. Tokens are never",
            "converted to SQL NULL: a source cell is never NULL, and TRY_CAST(col AS DOUBLE) IS",
            "NULL exactly on token values. 5,573 field_of_study rows carry UNITID='NA'. Variable",
            "meaning, cohort and measurement years: institution_cohort_map_most_recent and",
            "field_of_study_cohort_map (per variable). The institution file's 3,379 columns and",
            "the program file's 230 columns are all dictionary-labelled; four institution columns",
            "differ from their dictionary spelling by letter case only (D150_4_AIANOLD,",
            "D150_4_HISPOLD, D150_L4_AIANOLD, D150_L4_HISPOLD).",
        ])

    inv = physical_inventory(con)
    con.close()

    receipt = {
        "plan_frozen_utc": PLAN["frozen_utc"],
        "db": DB_NAME,
        "db_bytes": db_path.stat().st_size,
        "db_sha256": sha256_path(db_path),
        "started_utc": started,
        "tables": [{"table": t, "rows": n} for t, n in sorted(inv["base_tables"].items())],
        "total_rows": sum(inv["base_tables"].values()),
        "build": detect_build_provenance(command="python build_database.py"),
    }
    (work / "build-receipt.json").write_text(
        json.dumps(receipt, indent=2, default=str) + "\n", encoding="utf-8")
    print(f"\nBuilt {db_path} ({receipt['db_bytes']:,} bytes, sha256 {receipt['db_sha256'][:12]}...)")
    print(f"Tables: {len(inv['base_tables'])} base, {receipt['total_rows']:,} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
