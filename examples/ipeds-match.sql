-- Example 1: College Scorecard <-> IPEDS directory match (coverage counts).
--
-- Attach the published artifacts (registry-pinned revisions):
--   ATTACH 'https://huggingface.co/datasets/Nason/college-scorecard-database/resolve/<revision>/college-scorecard.duckdb' AS db (READ_ONLY);
--   ATTACH 'https://huggingface.co/datasets/Nason/ipeds-database/resolve/ef6e32006afbe63f877853dcd4f515833e14f5e8/ipeds.duckdb' AS ipeds (READ_ONLY);
-- (The tested run attached hash-verified local copies of the same artifacts.)
--
-- Match grain: UNITID (TEXT on the Scorecard side; IPEDS unitid cast to
-- VARCHAR) against the LATEST IPEDS directory year (base.hd, year = max).
-- This is a DIRECTORY-PRESENCE check, not an entity resolution: unmatched
-- Scorecard rows are mostly OPEID6-only reporting roots (program file rows
-- with UNITID='NA' are excluded from the match denominator), closed or
-- newly-certified units outside the 2025 directory year, and non-IPEDS
-- reporters. Align years and reporting roots before any substantive join.

WITH latest AS (
  SELECT max(year) AS y FROM ipeds.base.hd
),
ids AS (
  SELECT DISTINCT CAST(unitid AS VARCHAR) AS unitid
  FROM ipeds.base.hd WHERE year = (SELECT y FROM latest)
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
