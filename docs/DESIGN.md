# Design notes

Short record of the decisions behind the dashboard. Methods shown to users
live in `metrics/templates/metrics/methods.html`; this file is for
maintainers.

## Shape

- Public, read-only, no authentication. Django 6 + pandas 3, SQLite, uv.
- Server-rendered templates. Charts are Plotly: Python builds the figure
  JSON (`metrics/charts.py`), the browser draws it with `plotly.min.js`,
  served by whitenoise straight out of the plotly wheel (`STATICFILES_DIRS`),
  so there is no CDN and no JavaScript build. The cost is a 4.8 MB script
  (compressed after `collectstatic`).
- Dark and light themes via CSS variables (`prefers-color-scheme` plus a
  stored manual toggle); `dashboard.js` re-themes figures. Layout is a CSS
  grid that collapses to one column on phones.
- Storage is one long table, `Observation(series, geo, period, value, low,
  high, is_estimate, flag)`, unique per series/geo/period. A missing period
  is a missing row, so a chart gap can never be a stored zero.

## Pipeline

`fetch_*` commands download public files into `data/raw/` (gitignored, cached,
re-run with `--force`). `build_metrics` runs pure pandas transforms
(`metrics/transforms/`) over those files and replaces each step's series
(idempotent). A step with no raw input is skipped with a reason, not an
error. Only small sourced reference CSVs (`data/reference/`) and a tiny
sample (`metrics/tests/fixtures/raw/`) are committed.

The Census key is read from `CENSUS_API_KEY` only. Without it `fetch_acs` is
skipped and the ACS series is absent; the site does not depend on it
(SAHIE needs no key and drives the gap estimate).

## Honesty rules (enforced in code)

- Anything computed is labeled ESTIMATE and carries low/high (`gap.py`).
- Published one-off estimates live in `data/reference/published_estimates.csv`
  with source links and quotes, and are only displayed as reference points.
- `charts.add_series` reindexes to a complete date range (gaps = NaN, never
  zero or interpolated) and splits traces at known breaks, drawing a dotted
  marker; tests cover this.
- National and group sums are published only for periods where every unit
  reported. One helper enforces it for the HCRIS, SAHIE, ACS, CMS-64 and gap
  national totals (`common.complete_sum`; the gap total in `gap.national_gap`),
  next to `national_from_states` and `compare.group_totals`. A year or line
  missing any of the 50 states + DC gets no US row, never an understated one.
  `dsh_total` likewise needs both DSH components. The pooled cost per
  uninsured person is a ratio over the never-expanded states, not a national
  sum, so it is not subject to this rule.

## Gap-spending estimate

`population = share of year not expanded x SAHIE uninsured 18-64 <= 138% FPL`;
`cost per uninsured = HCRIS uncompensated care / SAHIE uninsured <65`, pooled
over states unexpanded all year; `gap cost = population x cost per
uninsured`. Range: SAHIE 90% margins of error (state margins combined in
quadrature, assuming independence) x two cost definitions (charity only vs
charity + bad debt). Not covered by the range: already-eligible and
ineligible-immigrant uninsured, non-hospital providers, equal-cost
assumption, form changes. The 2024 result is checked against KFF's 2024
coverage-gap counts (8 states), which must be lower because KFF counts only
adults below 100% FPL.

SAHIE replaced ACS B27016 as the primary population source because B27016
needs a Census API key, changed its age band (18-64 to 19-64) in 2017 and
has no 2020 1-year file. SAHIE is keyless and has one age band throughout.

## Sources (all fetched from official public endpoints)

| Data | Source | Coverage used |
|---|---|---|
| Medicaid/CHIP point-in-time enrollment | CMS PI dataset (data.medicaid.gov) | 2013-09 baseline, then 2017-06 to 2026-07 |
| Medicaid enrollees, expansion adult group | CMS New Adult Group (CMS-64) | 2014-01 to 2025-06 |
| Medicaid expenditures (emergency, DSH) | CMS-64 Financial Management Report | FY2014-FY2025 |
| Hospital charity care, bad debt, uncompensated care | CMS Hospital Provider Cost Report (data.cms.gov) | dataset years 2011-2024 |
| Uninsured by income | Census SAHIE | 2012-2024 |
| Employer premiums | KFF EHBS 2026 | 1999-2026 (2012+ shown) |
| National health expenditure | CMS OACT NHE summary (2024 release) | 1960-2024 |
| Marketplace selected-plan premiums | CMS OEP state PUFs | 2020-2026 (national 2023-2026 only) |
| Marketplace benchmark premium | KFF compilation | plan years 2014-2027 |
| Expansion status/dates | KFF, as of Nov 2026 | 51 units |

## Breaks and limits

- **HCRIS S-10.** CMS revised the worksheet instructions for cost reporting
  periods beginning on or after 2016-10-01 (FY2018 IPPS final rule). In the
  data.cms.gov dataset-year labeling (year N = periods beginning Oct N-1 to
  Sep N) that is dataset year 2017, which is where charts break. The brief's
  lead of "October 2017" was not confirmed and is not used.
- **PI enrollment** has no months Oct 2013 to May 2017; the national series
  starts June 2017. A "KFF June 2017 methodology change" lead was not
  confirmed and is not used; the break is drawn from the data's own gap.
- **CMS-64 monthly counts** show dips in 2014-2015 that are present in the
  published files; shown as published.
- **EHBS:** weighting changed in 2020, firm-size categories revised in 2022;
  KFF does not flag a premium-series break, so none is drawn, only noted.
- **NHE:** one vintage; CMS revises the full history at each benchmark.
- **OEP:** several states "not reported" in 2020-2022, so no national average
  is drawn for those years.
- **Not found:** individual-market premiums before 2014; monthly state
  enrollment for 2012 to mid-2013.

## Lead corrections found while verifying sources

- The $6.4B figure is from Garthwaite, Gross & Notowidigdo (NBER WP 21290,
  2015), a projection of 2022 hospital uncompensated care in non-expansion
  states, not Dranove et al.
- Brookings' $11.9B (Fiedler, Nov 2021) is a modeled improvement in
  hospital margins from a policy, not a cost.
- ASPE's $1.5B (Aug 2014) is projected 2014 savings for non-expansion
  states from coverage that existed, not a cost of the gap.
- KFF state coverage-gap counts exist for only 8 states.
