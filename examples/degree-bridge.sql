-- Example 2: Field-of-study rows against the NCES CIP2020->SOC2018 degree
-- bridge, at the ONLY defensible resolution: the 4-digit CIP prefix.
--
-- Input `pairs`: the real (non-sentinel) CIP6 x SOC pairs of the NCES
-- CIP2020-SOC2018 crosswalk forward listing (5,723 unique pairs, 1,948
-- CIP6 programs; sentinel "no match" codes excluded). The tested run
-- derived them from the pinned official workbook
-- (https://nces.ed.gov/ipeds/cipcode/Files/CIP2020_SOC2018_Crosswalk.xlsx,
-- sha256 ba3d59a1...) because the nces-cip-soc datapond dataset was not yet
-- published at run time; swap in that dataset's pair table when it is live.
--   CREATE TEMP TABLE pairs AS SELECT * FROM read_csv('pairs.csv', all_varchar=true, header=true);
--   -- columns: cip6 (e.g. '01.0101'), soc (e.g. '19-1011')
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
