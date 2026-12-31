# Evidence index

Run in a sandbox (Python 3.12, pandas 3, SQLite). Data is synthetic, generated with a fixed seed.

| File | What it shows |
|---|---|
| `tests.log` | 29 tests pass: parsing, source and campaign mapping, defect detection, reconciliation, SQL against independent calculations, idempotency, safety gates, dashboard build |
| `ground-truth.log` | Problems were injected at known counts. The pipeline found every one, no more and no fewer |
| `reconciliation.log` | Ad spend and leads tie back to the raw exports step by step |
| `idempotency.log` | Running twice gives identical KPIs and identical loaded tables |
| `gate-garbage-export.log` | A Meta export with 30% bad spend values is refused (exit 2) and the existing database is unchanged |
| `gate-renamed-column.log` | A renamed GA4 column stops the run (exit 3) |
| `timing.log` | Local run time on the sample |
| `summary.json` | The results above in one file |

## What was NOT done

- No real client data. The numbers are synthetic and say nothing about a real business.
- The gap between platform-claimed conversions and CRM leads is built into the sample data by design. It shows how the pipeline surfaces such a gap, not how large it is in practice.
- No calls to the Google Ads, Meta or GA4 APIs. The pipeline reads exported files.
- Hours saved were not measured. That needs the baseline study in `docs/baseline-time-study.md`.
- The views were not connected to Looker Studio, Power BI or Metabase.
- No scheduled runs or failure alerts.
- The dashboard was checked by building it, validating its HTML and testing its contents, not by viewing it in a browser or user testing.
