# Tested examples

Both examples were executed against the built database and hash-verified
copies of the referenced artifacts on 2026-12-26; expected outputs are in
`expected-results/`.

## 1. `ipeds-match.sql` — IPEDS directory match

Directory-presence counts of Scorecard identifiers in the latest IPEDS
directory year (`Nason/ipeds-database`, pinned revision `ef6e3200...`,
`base.hd` max year 2025, 5,985 units):

| part | total | matched |
|---|---:|---:|
| institution UNITIDs | 6,272 | 5,802 |
| field_of_study distinct numeric UNITIDs | 6,012 | 5,791 |

This is a presence check, not entity resolution. The 5,573 program rows with
`UNITID='NA'` are outside the match denominator (OPEID6-only reporting
roots). Unmatched rows are mostly units outside the 2025 directory year or
non-IPEDS reporters. Align years, campuses and reporting roots (OPEID6 vs
UNITID) before a substantive join.

## 2. `degree-bridge.sql` — NCES CIP→SOC degree bridge at CIP4

The `pairs` table of the published **nces-cip-soc** datapond dataset
(`Nason/nces-cip-soc-database`, revision `19ce20a6...`; the 5,723 real
unique forward pairs of the NCES CIP2020→SOC2018 crosswalk over 1,948 CIP6
programs — sentinel "no match" codes excluded) is bridged to the program
file at the **4-digit CIP prefix**, the only resolution the Scorecard
program key supports: **218,402 of 223,587** program rows have a CIP4 prefix
represented by at least one matched NCES program. The most common unbridged
prefixes are `3099`, `5111`, `3000`, `5199`. Parts (c)/(d) report the
overlap by credential level and 2-digit CIP family with observed vs `PS` vs
`NA` one-year-earnings counts side by side. The tested run also re-derived
the pair list from the pinned official workbook (sha256 `ba3d59a1...`)
directly: identical 5,723 pairs, identical results.

### Resolution limits (apply to both examples)

- CIP4 is a broader grouping than CIP6: a bridged prefix means at least one
  six-digit program under it has a SOC match, nothing more.
- Never imply placement into linked occupations; the crosswalk describes
  curricular content, not employment outcomes.
- Align completion cohorts, campuses and reporting roots before comparing;
  never multiply group-level earnings across campuses; never average medians
  into a national median.
- `PS`/`NA` are tokens, never zero: report observed and suppressed counts
  together.
