import datetime as dt
import hashlib
import sqlite3
from pathlib import Path

import pandas as pd
import pytest

from dashboard.build import build
from etl import pipeline as p
from etl.make_sample_data import generate

ROOT = Path(__file__).resolve().parent.parent
CMAP, CALIAS = ROOT / "config" / "channel_map.csv", ROOT / "config" / "campaign_aliases.csv"


@pytest.fixture
def data(tmp_path):
    raw = tmp_path / "raw"
    truth = generate(raw, seed=7, days=150)
    return raw, truth, tmp_path


def run(raw, tmp, name="a", **kw):
    return p.run(raw, tmp / f"{name}.db", tmp / f"out_{name}", channel_map=CMAP, campaign_aliases=CALIAS, **kw)


# ---- parsing and mapping rules
@pytest.mark.parametrize("v,exp", [("1,234.56", 1234.56), ("$99", 99.0), (12, 12.0), ("--", None), ("", None), (None, None)])
def test_parse_amount(v, exp):
    assert p.parse_amount(v) == exp


@pytest.mark.parametrize("v,exp", [("Dec 1, 2026", dt.date(2026, 12, 1)), ("20261201", dt.date(2026, 12, 1)), (20261201, dt.date(2026, 12, 1)),
                                   ("2026-12-01", dt.date(2026, 12, 1)), ("12/01/2026", dt.date(2026, 12, 1)), ("(not set)", None), ("TBD", None)])
def test_parse_date(v, exp):
    assert p.parse_date(v) == exp


def test_campaign_name_variants_share_one_key():
    keys = {p.campaign_key(v) for v in ["Spring Promo - Search", "spring-promo-search", "Spring_Promo_Search", "SPRING-PROMO-SEARCH"]}
    assert keys == {"spring-promo-search"}


def test_every_source_spelling_maps_to_a_channel():
    cm = pd.read_csv(CMAP, dtype=str)
    lookup = {p.norm_text(s): c for s, c in zip(cm.source, cm.channel)}
    for spelling, ch in [("Google Ads", "google_ads"), ("ADWORDS", "google_ads"), ("FB", "meta_ads"), ("Meta", "meta_ads"), ("Instagram", "meta_ads"), ("Newsletter", "email")]:
        assert lookup[p.norm_text(spelling)] == ch
    assert "podcast ad" not in lookup


def test_ga4_medium_beats_source_so_google_organic_is_not_google_ads():
    lookup = {"google": "google_ads"}
    assert p.ga4_channel("google", "organic", lookup) == "organic_search"
    assert p.ga4_channel("google", "cpc", lookup) == "google_ads"
    assert p.ga4_channel("(direct)", "(none)", lookup) == "direct"
    assert p.ga4_channel("mystery", "widget", lookup) == "unattributed"


# ---- pipeline against ground truth
def test_pipeline_catches_exactly_what_was_injected(data):
    raw, truth, tmp = data
    rep = run(raw, tmp)
    for src in ("google_ads", "meta_ads", "ga4", "leads"):
        assert rep["counts"][src]["duplicates"] == truth[src]["duplicates"], src
        assert rep["counts"][src]["quarantined"] == truth[src]["quarantined"], src
    assert rep["loaded"] is True


def test_every_row_is_accounted_for(data):
    raw, _, tmp = data
    for c in run(raw, tmp)["counts"].values():
        assert c["raw_rows"] == c["loaded"] + c["duplicates"] + c["quarantined"]


def test_repeat_submissions_are_flagged_exactly(data):
    raw, truth, tmp = data
    run(raw, tmp)
    con = sqlite3.connect(tmp / "a.db")
    assert con.execute("SELECT SUM(is_repeat) FROM leads").fetchone()[0] == truth["leads"]["repeat_submissions"]


def test_unattributed_alias_and_unmapped_campaigns(data):
    raw, truth, tmp = data
    run(raw, tmp)
    con = sqlite3.connect(tmp / "a.db")
    assert con.execute("SELECT COUNT(*) FROM leads WHERE channel='unattributed'").fetchone()[0] == truth["leads"]["unattributed"]
    assert con.execute("SELECT COUNT(*) FROM leads WHERE campaign_key='spring-promo-search'").fetchone()[0] >= truth["leads"]["alias_resolved"]
    assert con.execute("SELECT COUNT(*) FROM leads WHERE campaign_key='summer-sale-test'").fetchone()[0] == truth["leads"]["unmapped_campaign"]


def test_bad_rows_are_set_aside_with_reasons(data):
    raw, _, tmp = data
    run(raw, tmp)
    con = sqlite3.connect(tmp / "a.db")
    reasons = " | ".join(r[0] for t in ("google_ads", "meta_ads", "ga4", "leads") for r in con.execute(f"SELECT reason FROM quarantine_{t}"))
    for expected in ("unparseable cost", "unparseable impressions", "unparseable date", "closed before created", "won without deal value", "unparseable created date"):
        assert expected in reasons


def test_spend_bridge_ties_out_and_lead_bridge_ties_out(data):
    raw, _, tmp = data
    rep = run(raw, tmp)
    assert rep["spend_bridge"]["ties_out"] and rep["lead_bridge"]["ties_out"]
    assert abs(sum(s["amount"] for s in rep["spend_bridge"]["steps"]) - rep["spend_bridge"]["loaded"]) < 0.02


def test_channel_cost_per_lead_matches_independent_pandas_calculation(data):
    raw, _, tmp = data
    run(raw, tmp)
    con = sqlite3.connect(tmp / "a.db")
    ad, leads = pd.read_sql("SELECT * FROM ad_daily", con), pd.read_sql("SELECT * FROM leads", con)
    spend = ad.groupby("platform").spend.sum()
    n = leads[leads.is_repeat == 0].groupby("channel").size()
    got = pd.read_sql("SELECT channel, cpl FROM v_channel_summary WHERE spend>0", con).set_index("channel").cpl
    for ch in ("google_ads", "meta_ads"):
        assert got[ch] == round(spend[ch] / n[ch], 2)


def test_campaign_return_matches_independent_calculation(data):
    raw, _, tmp = data
    run(raw, tmp)
    con = sqlite3.connect(tmp / "a.db")
    ad, leads = pd.read_sql("SELECT * FROM ad_daily", con), pd.read_sql("SELECT * FROM leads", con)
    key = "brand-search"
    won = leads[(leads.campaign_key == key) & (leads.is_repeat == 0) & (leads.status == "won")].deal_value.sum()
    expect = round(won / ad[ad.campaign_key == key].spend.sum(), 2)
    got = pd.read_sql("SELECT roas FROM v_campaign_summary WHERE campaign='Brand Search'", con).roas[0]
    assert got == expect


def test_rerun_is_idempotent(data):
    raw, _, tmp = data
    a, b = run(raw, tmp, "a"), run(raw, tmp, "b")
    assert a["kpis"] == b["kpis"]
    ca, cb = sqlite3.connect(tmp / "a.db"), sqlite3.connect(tmp / "b.db")
    for t in ("ad_daily", "sessions_daily", "leads"):
        pd.testing.assert_frame_equal(pd.read_sql(f"SELECT * FROM {t} ORDER BY 1,2,3", ca), pd.read_sql(f"SELECT * FROM {t} ORDER BY 1,2,3", cb))


# ---- safety gates
def test_garbage_export_is_rejected_and_old_database_survives(data):
    raw, _, tmp = data
    run(raw, tmp)
    before = hashlib.sha256((tmp / "a.db").read_bytes()).hexdigest()
    m = pd.read_csv(raw / "meta_ads.csv", dtype=object)
    m.loc[m.sample(frac=0.3, random_state=1).index, "Amount spent (USD)"] = "n/a"
    m.to_csv(raw / "meta_ads.csv", index=False)
    rep = run(raw, tmp)
    assert rep["loaded"] is False
    assert any(c["status"] == "fail" and "reject rate" in c["name"] for c in rep["checks"])
    assert hashlib.sha256((tmp / "a.db").read_bytes()).hexdigest() == before


def test_renamed_ga4_column_is_a_source_error(data):
    raw, _, tmp = data
    g = pd.read_csv(raw / "ga4_sessions.csv", dtype=object).rename(columns={"sessions": "visits"})
    g.to_csv(raw / "ga4_sessions.csv", index=False)
    with pytest.raises(p.SourceError):
        run(raw, tmp)


def test_missing_google_header_is_a_source_error(data):
    raw, _, tmp = data
    text = (raw / "google_ads.csv").read_text().replace("Day,Campaign", "Date,Campaign")
    (raw / "google_ads.csv").write_text(text)
    with pytest.raises(p.SourceError):
        run(raw, tmp)


def test_dashboard_builds_from_the_warehouse(data):
    raw, _, tmp = data
    run(raw, tmp)
    text = Path(build(tmp / "a.db", tmp / "out_a" / "run_report.json", tmp / "d.html")).read_text()
    assert "Cost per paid lead" in text and "<svg" in text and "https://" not in text.replace("https://fonts.", "")
