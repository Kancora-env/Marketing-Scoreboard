# Marketing Scoreboard

Turns four exports (Google Ads, Meta Ads, Google Analytics, CRM leads) into one reconciled database and a dashboard that rebuilds in under a second. All sample data here is synthetic.

```
google_ads.csv ───┐
meta_ads.csv ─────┼─► clean ─► map channels and campaigns ─► check ─► reconcile ─► data/warehouse.db ─► dist/dashboard.html
ga4_sessions.csv ─┤                                              │
crm_leads.csv ────┘                                              └─► out/quarantine_*.csv   (rows a person must fix)
```

## Run it

```bash
pip install pandas pytest
python -m etl.make_sample_data data/raw     # synthetic messy exports (skip with real data)
python -m etl.pipeline                      # exit 0 loaded, 2 data-quality failure, 3 export layout changed
python dashboard/build.py                   # writes dist/dashboard.html
python -m pytest                            # 29 tests
python scripts/run_evidence.py              # regenerates evidence/
```

## What the pipeline fixes

| Problem in the exports | What happens |
|---|---|
| Title rows above the header and a Total footer (Google Ads) | Header found by name, footer ignored |
| Dates as `Dec 1, 2026`, `20261201`, ISO and `MM/DD/YYYY` | All parsed to one format |
| Numbers as text such as `1,234.56` or `--` | Parsed, or set aside with a reason |
| Rows exported twice | Removed and counted |
| Source spelt `fb`, `Facebook`, `Meta`, `google / cpc` | Mapped to one channel through `config/channel_map.csv` |
| Google organic confused with Google Ads | GA4 medium is checked before source |
| Campaign names like `Spring_Promo_Search` and `spring-promo-search` | Normalized to one key |
| A misspelt campaign the rule cannot guess | Add a line to `config/campaign_aliases.csv` |
| The same person submitting a form twice within 30 days | Kept, flagged, and not counted as a new lead |
| Source we cannot map | Loaded as "unattributed", counted, and warned about above 15% |
| Export layout changed (renamed column) | Run stops with exit 3 |
| More than 10% of a source is bad | Run stops with exit 2; the previous database is untouched |

Every run proves that rows in = loaded + duplicates + set aside, that ad spend ties back to the exports, and that the lead count reconciles to unique people.

## Weekly routine

1. Drop the new exports into `data/raw/` under the same file names.
2. Run the pipeline and open the dashboard.
3. Fix anything in `out/quarantine_*.csv` at the source, or add an alias, then rerun.

## Adapting to a real client

- Check column names against their exports, and extend `config/channel_map.csv` with the sources they actually use.
- Agree the definitions on the dashboard (lead, qualified, return) with the client before sharing it.
- Fix tracking at the root with `docs/tracking-conventions.md`. Every alias you add is a sign the convention is not being followed.
- To use Looker Studio, Power BI or Metabase, move the tables to BigQuery or Postgres and point the tool at the `v_*` views in `sql/views.sql`. Not tested here.
- Measure the manual baseline first: `docs/baseline-time-study.md`.

## Known limits

- Attribution is last known source in the CRM. It will not show assisted conversions or multi-touch journeys.
- Return on ad spend is by lead creation month, so recent months are understated until deals close.
- Ad platform reporting is taken as exported. This project does not call the platform APIs.
- SQLite is single-user and file-based. Use Postgres or a warehouse for concurrent users.
- The dashboard loads two web fonts from Google Fonts and falls back to system fonts if blocked.
