-- Example 2: Field-of-study rows against the NCES CIP2020->SOC2018 degree
-- bridge, at the ONLY defensible resolution: the 4-digit CIP prefix.
--
-- Input: the `pairs` table of the published nces-cip-soc datapond dataset -
-- the 5,723 real (non-sentinel) CIP6 x SOC pairs of the NCES CIP2020-SOC2018
-- crosswalk forward listing over 1,948 CIP6 programs (workbook sha256
-- ba3d59a1..., published 2020-04-30):
--   ATTACH 'https://huggingface.co/datasets/Nason/nces-cip-soc-database/resolve/19ce20a62b09338d8bc47dafbad7ebedc17f58f7/nces_cip_soc.duckdb' AS cipsoc (READ_ONLY);
--   CREATE TEMP TABLE pairs AS SELECT cip2020_code AS cip6, soc2018_code AS soc FROM cipsoc.pairs;
-- (The tested run attached a hash-verified local copy of that artifact,
-- sha256 fa156d6b..., and cross-checked the pair list against the pinned
-- official workbook itself: identical 5,723 pairs.)
--
-- RESOLUTION LIMITS (read before using any number below):
-- * CIP4 (Scorecard CIPCODE) is a BROADER grouping than the crosswalk's
--   CIP6: "matched prefix" means at least one 6-digit program under the
--   4-digit prefix has a SOC match - NOT that every program in the row's
--   cell does, and NOT that graduates work in those occupations.
-- * Never imply placement into linked occupations; the crosswalk is a
--   curricular-content bridge, not an employment outcome.
-- * Align completion cohorts, campuses and reporting roots (OPEID6 vs
--   UNITID) before any substantive comparison; never multiply earnings
--   across campuses, never average medians into a national median.
-- * Earnings cells are cohort medians with suppression: report observed
--   (numeric) vs PS vs NA counts together, as below.

WITH matched_cip4 AS (
  SELECT DISTINCT substr(replace(cip6, '.', ''), 1, 4) AS cip4
  FROM pairs
),
f AS (
  SELECT CIPCODE, CREDLEV, CREDDESC, EARN_MDN_HI_1YR,
         (CIPCODE IN (SELECT cip4 FROM matched_cip4)) AS bridged
  FROM db.field_of_study
)

-- (a) headline coverage: program rows whose CIP4 prefix is represented by
--     at least one matched NCES program
SELECT 'rows_total' AS metric, count(*) AS value FROM f
UNION ALL
SELECT 'rows_with_bridged_cip4_prefix', count(*) FROM f WHERE bridged
ORDER BY metric;

-- (b) most common UNBRIDGED prefixes (rows whose CIP4 has no matched program)
SELECT CIPCODE, count(*) AS rows_unbridged
FROM f WHERE NOT bridged
GROUP BY 1 ORDER BY 2 DESC, 1 LIMIT 10;

-- (c) overlap by credential level, with observed vs suppressed one-year
--     earnings counts (tokens never treated as values)
SELECT CREDLEV, any_value(CREDDESC) AS credential,
       count(*)                                   AS rows_total,
       count(*) FILTER (WHERE bridged)            AS rows_bridged,
       count(*) FILTER (WHERE bridged AND TRY_CAST(EARN_MDN_HI_1YR AS DOUBLE) IS NOT NULL) AS bridged_earn_observed,
       count(*) FILTER (WHERE bridged AND EARN_MDN_HI_1YR = 'PS') AS bridged_earn_ps,
       count(*) FILTER (WHERE bridged AND EARN_MDN_HI_1YR = 'NA') AS bridged_earn_na
FROM f
GROUP BY CREDLEV ORDER BY CREDLEV;

-- (d) overlap by 2-digit CIP family (field), same outcome accounting
SELECT substr(CIPCODE, 1, 2) AS cip2_family,
       count(*)                        AS rows_total,
       count(*) FILTER (WHERE bridged) AS rows_bridged,
       count(*) FILTER (WHERE bridged AND TRY_CAST(EARN_MDN_HI_1YR AS DOUBLE) IS NOT NULL) AS bridged_earn_observed,
       count(*) FILTER (WHERE bridged AND EARN_MDN_HI_1YR = 'PS') AS bridged_earn_ps,
       count(*) FILTER (WHERE bridged AND EARN_MDN_HI_1YR = 'NA') AS bridged_earn_na
FROM f
GROUP BY 1 ORDER BY 1;
