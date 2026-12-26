import csv
import gzip
import hashlib
import json
import sys
from pathlib import Path

import duckdb
import pytest

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))

import build_database as bd  # noqa: E402

PLAN = json.loads((REPO / "plan.json").read_text(encoding="utf-8"))


# ---------------------------------------------------------------- plan pins

def test_plan_integrity():
    d = PLAN["downloads"]
    for key in ("institution_zip", "field_of_study_zip", "dictionary_xlsx"):
        src = d[key]
        assert src["url"].startswith("https://")
        assert len(src["sha256"]) == 64 and src["bytes"] > 0
        assert src["last_modified"] and src["retrieved_utc"]
    assert d["institution_zip"]["archive_metadata_excluded"] == [
        "__MACOSX/._Most-Recent-Cohorts-Institution.csv"]
    cs = PLAN["committed_sources"]
    assert cs["most_recent_cohorts_institution.csv.gz"]["member_sha256"] == \
        d["institution_zip"]["member_sha256"]
    assert cs["most_recent_cohorts_field_of_study.csv.gz"]["member_sha256"] == \
        d["field_of_study_zip"]["member_sha256"]
    assert cs["CollegeScorecardDataDictionary.xlsx"]["sha256"] == d["dictionary_xlsx"]["sha256"]


def test_plan_controls_coherent():
    ci = PLAN["controls"]["institution"]
    cf = PLAN["controls"]["field_of_study"]
    assert ci["unitid_distinct"] == ci["rows"]  # UNITID unique in this edition
    assert sum(ci["md_earn_wne_p10"].values()) == ci["rows"]
    assert sum(cf["earn_mdn_hi_1yr"].values()) == cf["rows"]
    # the four-part key removes ALL collisions in this edition; the three-part
    # key alone collapses rows and must never be used
    assert cf["key4_unitid_opeid6_cip_credlev_excess_rows"] == 0
    assert cf["key3_unitid_cip_credlev_excess_rows"] > 0
    assert set(PLAN["missing_tokens"]) == {"PS", "NA"}
    census = PLAN["token_census_2026_12_26"]
    for part in ("institution", "field_of_study"):
        assert census[part]["empty"] == 0 and census[part]["NULL"] == 0


def test_committed_sources_match_plan():
    for name, meta in PLAN["committed_sources"].items():
        p = REPO / "sources" / name
        assert p.exists(), name
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
        assert digest == (meta.get("gz_sha256") or meta["sha256"]), name
        assert p.stat().st_size == (meta.get("gz_bytes") or meta["bytes"]), name


# ------------------------------------------------------- fixture: CSV load

def _write_gz(path: Path, text: str) -> str:
    raw = text.encode("utf-8")
    with gzip.open(path, "wb") as f:
        f.write(raw)
    return hashlib.sha256(raw).hexdigest()


FIXTURE = (
    "UNITID,OPEID6,CIPCODE,CREDLEV,EARN\n"
    '00123,001002,0101,3,PS\n'
    'NA,001002,0101,5,NA\n'
    '"00999",001003,"0101",3,"-12.5"\n'
    '00456,001004,"01\n01",3,0\n'      # embedded newline in a quoted cell
)


def test_fixture_load_preserves_tokens_zeros_and_line_locators(tmp_path):
    csv_path = tmp_path / "fixture.csv"
    csv_path.write_text(FIXTURE, encoding="utf-8")
    con = duckdb.connect()
    header = bd.load_csv_table(con, "fixture", csv_path, "fixture.csv", 5, 4, tmp_path)
    assert header == ["UNITID", "OPEID6", "CIPCODE", "CREDLEV", "EARN"]
    rows = con.execute("SELECT UNITID, CIPCODE, EARN, source_line, source_file "
                       "FROM fixture ORDER BY source_line").fetchall()
    assert rows[0] == ("00123", "0101", "PS", 2, "fixture.csv")      # leading zeros + token
    assert rows[1] == ("NA", "0101", "NA", 3, "fixture.csv")         # NA kept verbatim
    assert rows[2] == ("00999", "0101", "-12.5", 4, "fixture.csv")   # negative value text
    assert rows[3][1] == "01\n01" and rows[3][3] == 5                # embedded newline; start line
    nulls = con.execute("SELECT count(*) FROM fixture WHERE UNITID IS NULL OR EARN IS NULL").fetchone()[0]
    assert nulls == 0


def test_fixture_ragged_row_rejected(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("A,B\n1,2\n3\n", encoding="utf-8")
    con = duckdb.connect()
    with pytest.raises(SystemExit, match="ragged"):
        bd.load_csv_table(con, "bad", p, "bad.csv", 2, 2, tmp_path)


def test_fixture_header_drift_rejected(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("A,B,C\n1,2,3\n", encoding="utf-8")
    con = duckdb.connect()
    with pytest.raises(SystemExit, match="header fields"):
        bd.load_csv_table(con, "bad", p, "bad.csv", 2, 1, tmp_path)


def test_fixture_row_count_gate(tmp_path):
    p = tmp_path / "bad.csv"
    p.write_text("A,B\n1,2\n", encoding="utf-8")
    con = duckdb.connect()
    with pytest.raises(SystemExit, match="rows"):
        bd.load_csv_table(con, "bad", p, "bad.csv", 2, 99, tmp_path)


def test_fixture_decompress_identity_gate(tmp_path):
    gz = tmp_path / "x.csv.gz"
    _write_gz(gz, "A,B\n1,2\n")
    with pytest.raises(SystemExit, match="sha256"):
        bd.decompress(gz, tmp_path / "x.csv", "0" * 64)


# --------------------------------------------------- key-collision gate SQL

def test_key_collision_gate_sql_detects_future_collision():
    """The gate must FAIL (count > 0) when a future edition collides on the
    four-part key - row identity is preserved, never deduplicated."""
    con = duckdb.connect()
    con.execute("CREATE TABLE field_of_study AS SELECT * FROM (VALUES "
                "('1','A','0101','3'), ('1','A','0101','3'), ('2','A','0101','3')) "
                "t(UNITID, OPEID6, CIPCODE, CREDLEV)")
    excess = con.execute("SELECT count(*) - count(distinct (UNITID, OPEID6, CIPCODE, CREDLEV)) "
                         "FROM field_of_study").fetchone()[0]
    assert excess == 1


def test_multiset_digest_is_order_free_and_value_sensitive():
    a = bd.multiset_digest([["1", "PS"], ["2", "NA"]])
    b = bd.multiset_digest([["2", "NA"], ["1", "PS"]])
    c = bd.multiset_digest([["1", "PS"], ["2", "0"]])
    assert a == b and a != c


def test_cell_text_verbatim():
    import datetime as dt
    assert bd.cell_text(None) == ""
    assert bd.cell_text("PS") == "PS"
    assert bd.cell_text(dt.datetime(2026, 12, 9)) == "2026-12-09"
    assert bd.cell_text(3.0) == "3"
    assert bd.cell_text(3.5) == "3.5"


# ------------------------------------------- built database (when present)

DB = Path(__file__).resolve().parent.parent / "college-scorecard.duckdb"
import os  # noqa: E402

DB_PATH = Path(os.environ.get("SCORECARD_DB", DB))


@pytest.mark.skipif(not DB_PATH.exists(), reason="built database not present")
def test_built_db_controls():
    con = duckdb.connect(str(DB_PATH), read_only=True)
    ci = PLAN["controls"]["institution"]
    cf = PLAN["controls"]["field_of_study"]
    assert con.execute("SELECT count(*), count(distinct UNITID) FROM institution").fetchone() == \
        (ci["rows"], ci["unitid_distinct"])
    assert con.execute("SELECT count(*) - count(distinct (UNITID, OPEID6, CIPCODE, CREDLEV)) "
                       "FROM field_of_study").fetchone()[0] == 0
    assert con.execute("SELECT count(*) FROM field_of_study").fetchone()[0] == cf["rows"]
    # every shipped column is dictionary-labelled (case-insensitive for the 4 pinned spellings)
    case_map = PLAN["controls"]["known_case_only_dictionary_spellings"]
    inst_cols = [r[0] for r in con.execute(
        "SELECT column_name FROM information_schema.columns WHERE table_name='institution' "
        "AND column_name NOT IN ('source_line','source_file')").fetchall()]
    vars_ = {r[0] for r in con.execute('SELECT "VARIABLE NAME" FROM institution_dictionary').fetchall()}
    assert all(c in vars_ or case_map.get(c) in vars_ for c in inst_cols)
    con.close()
