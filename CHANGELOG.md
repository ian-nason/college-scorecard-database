# Changelog

## 1.0.0 (2026-12-26)

First release. College Scorecard Most Recent Cohorts institution-level file
(release of November 2, 2026; 6,272 rows x 3,379 columns) and field-of-study
file (release of October 15, 2026; 223,587 rows x 230 columns) as exact
VARCHAR snapshots with `source_line`/`source_file` row locators, plus every
sheet of the pinned CollegeScorecardDataDictionary.xlsx (modified
2026-12-09), including the variable-level cohort / measurement-year maps, as
verbatim tables, and a pinned `sources` table. Suppression and missing
tokens (`PS`, `NA`) are preserved byte-for-byte and never become SQL NULL.
Program-row identity is keyed on (UNITID, OPEID6, CIPCODE, CREDLEV); the
build fails on any future-edition collision instead of deduplicating.
