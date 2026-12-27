-- College Scorecard and IPEDS directory coverage
-- Runs as is in a fresh DuckDB session. Every input is attached at a fixed revision.
INSTALL httpfs;
LOAD httpfs;
ATTACH 'https://huggingface.co/datasets/Nason/college-scorecard-database/resolve/ed7f358f1d6afc485765361c66296a94c8dee505/college-scorecard.duckdb' AS db (READ_ONLY);
ATTACH 'https://huggingface.co/datasets/Nason/ipeds-database/resolve/ef6e32006afbe63f877853dcd4f515833e14f5e8/ipeds.duckdb' AS ipeds (READ_ONLY);

-- Directory presence alone cannot resolve campuses or align cohorts.
WITH latest AS (
  SELECT max(year) AS y FROM ipeds.main.hd
),
ids AS (
  SELECT DISTINCT CAST(unitid AS VARCHAR) AS unitid
  FROM ipeds.main.hd WHERE year = (SELECT y FROM latest)
)

SELECT 'ipeds directory year' AS part,
       (SELECT y FROM latest)      AS total,
       (SELECT count(*) FROM ids)  AS matched
UNION ALL
SELECT 'institution UNITIDs matched',
       count(*), count(ids.unitid)
FROM db.institution i LEFT JOIN ids ON i.UNITID = ids.unitid
UNION ALL
SELECT 'field_of_study distinct numeric UNITIDs matched',
       count(*), count(ids.unitid)
FROM (SELECT DISTINCT UNITID FROM db.field_of_study
      WHERE TRY_CAST(UNITID AS BIGINT) IS NOT NULL) f
LEFT JOIN ids ON f.UNITID = ids.unitid
ORDER BY part;
