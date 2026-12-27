-- Scorecard field rows with at least one mapped program in their four-digit family
-- Runs as is in a fresh DuckDB session. Every input is attached at a fixed revision.
INSTALL httpfs;
LOAD httpfs;
ATTACH 'https://huggingface.co/datasets/Nason/college-scorecard-database/resolve/ed7f358f1d6afc485765361c66296a94c8dee505/college-scorecard.duckdb' AS db (READ_ONLY);
ATTACH 'https://huggingface.co/datasets/Nason/nces-cip-soc-database/resolve/c8c44963ca870cc0b3901ca16583137840b9f68f/nces_cip_soc.duckdb' AS cipsoc (READ_ONLY);

-- A program family can correspond to many jobs. This is a coverage check only.
-- Keep PS and NA separate. Do not infer graduate placements from the bridge.
CREATE TEMP TABLE f AS
WITH matched_cip4 AS (
    SELECT DISTINCT substr(replace(cip2020_code, '.', ''), 1, 4) AS cip4
    FROM cipsoc.pairs
)
SELECT CIPCODE, CREDLEV, CREDDESC, EARN_MDN_HI_1YR,
       CIPCODE IN (SELECT cip4 FROM matched_cip4) AS bridged
FROM db.field_of_study;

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
