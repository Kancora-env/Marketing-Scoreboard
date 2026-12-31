"""Marketing Scoreboard pipeline: Google Ads + Meta Ads + GA4 + CRM leads -> one reconciled SQLite model.

Exit codes: 0 ok, 2 data-quality failure (database NOT replaced), 3 source structure error.
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import re
import sqlite3
import sys
import time
from pathlib import Path

import pandas as pd

AS_OF_DEFAULT = "2026-12-28"
PAID = ("google_ads", "meta_ads")
LEAD_STATUS = {"new", "mql", "sql", "won", "lost"}


class SourceError(Exception):
    pass


def _blank(v):
    return v is None or (not isinstance(v, str) and pd.isna(v))


def parse_amount(v):
    if _blank(v):
        return None
    if isinstance(v, (int, float)):
        return round(float(v), 2)
    s = str(v).strip().replace("$", "").replace(",", "")
    try:
        return round(float(s), 2) if s else None
    except ValueError:
        return None


def parse_date(v):
    if _blank(v):
        return None
    if isinstance(v, dt.datetime):
        return v.date()
    if isinstance(v, dt.date):
        return v
    if isinstance(v, (int, float)):
        v = str(int(v))
    s = str(v).strip()
    for fmt in ("%Y-%m-%d", "%m/%d/%Y", "%b %d, %Y", "%Y%m%d"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    return None


def norm_text(s):
    return re.sub(r"\s+", " ", str(s).strip().lower())


def campaign_key(s):
    if _blank(s):
        return ""
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", str(s).lower())).strip("-")


def ga4_channel(source, medium, lookup):
    m, s = norm_text(medium), norm_text(source)
    if m == "organic":
        return "organic_search"
    if m == "email":
        return "email"
    if m == "referral":
        return "referral"
    if m in ("(none)", "none"):
        return "direct"
    return lookup.get(s, "unattributed")


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _dedupe(df, cols):
    mask = df.duplicated(subset=cols, keep="first")
    return df[~mask], df[mask]


# ---------------------------------------------------------------- extract
def read_google(path):
    rows = list(csv.reader(open(path, newline="", encoding="utf-8")))
    hdr = next((i for i, r in enumerate(rows) if r and r[0].strip().lower() == "day"), None)
    if hdr is None:
        raise SourceError("Google Ads header row not found (expected a first cell 'Day')")
    cols = [c.strip().lower() for c in rows[hdr]]
    need = {"day", "campaign", "impressions", "clicks", "cost", "conversions"}
    if not need <= set(cols):
        raise SourceError(f"Google Ads columns missing: {sorted(need - set(cols))}")
    data = []
    for n, r in enumerate(rows[hdr + 1:], start=hdr + 2):
        if not any(x.strip() for x in r) or r[0].strip().lower().startswith("total"):
            continue
        data.append(dict(zip(cols, (r + [""] * len(cols))[:len(cols)]), source_row=n))
    return pd.DataFrame(data, columns=cols + ["source_row"], dtype=object)


def read_csv(path, need, label):
    df = pd.read_csv(path, dtype=object)
    df.columns = [c.strip().lower() for c in df.columns]
    if not set(need) <= set(df.columns):
        raise SourceError(f"{label} columns missing: {sorted(set(need) - set(df.columns))}")
    df = df.dropna(how="all")
    df["source_row"] = df.index + 2
    return df


# ---------------------------------------------------------------- clean
def clean_ads(raw, platform, c, alias):
    df, dups = _dedupe(raw, [c["day"], c["campaign"]])
    ok, rej = [], []
    for _, row in df.iterrows():
        d, imp, clk, sp = parse_date(row[c["day"]]), parse_amount(row[c["impressions"]]), parse_amount(row[c["clicks"]]), parse_amount(row[c["cost"]])
        cv = parse_amount(row[c["conv"]]) or 0.0
        name = "" if _blank(row[c["campaign"]]) else str(row[c["campaign"]]).strip()
        r = []
        if d is None:
            r.append("unparseable date")
        if imp is None:
            r.append("unparseable impressions")
        if clk is None:
            r.append("unparseable clicks")
        if sp is None:
            r.append("unparseable cost")
        if any(x is not None and x < 0 for x in (imp, clk, sp)):
            r.append("negative value")
        if not name:
            r.append("missing campaign")
        if r:
            rej.append({**row.to_dict(), "reason": "; ".join(r)})
        else:
            ok.append(dict(platform=platform, day=d.isoformat(), campaign=name, campaign_key=alias.get(campaign_key(name), campaign_key(name)),
                           impressions=int(imp), clicks=int(clk), spend=sp, platform_conversions=cv))
    return pd.DataFrame(ok), pd.DataFrame(rej), dups


def clean_ga4(raw, lookup, alias):
    df, dups = _dedupe(raw, ["date", "sessionsource", "sessionmedium", "sessioncampaign"])
    ok, rej = [], []
    for _, row in df.iterrows():
        d, s, e, k = parse_date(row["date"]), parse_amount(row["sessions"]), parse_amount(row["engagedsessions"]), parse_amount(row["keyevents"])
        r = []
        if d is None:
            r.append("unparseable date")
        if s is None or e is None or k is None:
            r.append("unparseable counts")
        elif min(s, e, k) < 0:
            r.append("negative value")
        if r:
            rej.append({**row.to_dict(), "reason": "; ".join(r)})
        else:
            camp = "" if _blank(row["sessioncampaign"]) or str(row["sessioncampaign"]).startswith("(") else campaign_key(row["sessioncampaign"])
            ok.append(dict(day=d.isoformat(), channel=ga4_channel(row["sessionsource"], row["sessionmedium"], lookup),
                           campaign_key=alias.get(camp, camp), sessions=int(s), engaged_sessions=int(e), key_events=int(k)))
    return pd.DataFrame(ok), pd.DataFrame(rej), dups


def clean_leads(raw, lookup, alias):
    df, dups = _dedupe(raw, ["lead_id"])
    ok, rej = [], []
    for _, row in df.iterrows():
        d, cl, val = parse_date(row.created_date), parse_date(row.closed_date), parse_amount(row.deal_value)
        st = str(row.status).strip().lower()
        r = []
        if d is None:
            r.append("unparseable created date")
        if st not in LEAD_STATUS:
            r.append("unknown status")
        if st == "won" and val is None:
            r.append("won without deal value")
        if st == "won" and cl is None:
            r.append("won without close date")
        if cl and d and cl < d:
            r.append("closed before created")
        if r:
            rej.append({**row.to_dict(), "reason": "; ".join(r)})
        else:
            ck = campaign_key(row.campaign)
            ok.append(dict(lead_id=row.lead_id.strip(), created_date=d.isoformat(), channel=lookup.get(norm_text(row.source), "unattributed"),
                           campaign_key=alias.get(ck, ck), status=st, deal_value=val if st == "won" else None,
                           closed_date=cl.isoformat() if cl else None, email_hash="" if _blank(row.email_hash) else str(row.email_hash)))
    leads = pd.DataFrame(ok).sort_values(["created_date", "lead_id"]).reset_index(drop=True)
    repeat, last_seen = [], {}
    for d, e in zip(leads.created_date, leads.email_hash):
        d = dt.date.fromisoformat(d)
        if e and e in last_seen and (d - last_seen[e]).days <= 30:
            repeat.append(1)
        else:
            repeat.append(0)
            if e:
                last_seen[e] = d
    leads["is_repeat"] = repeat
    return leads, pd.DataFrame(rej), dups


# ---------------------------------------------------------------- reconciliation and checks
def _sum_col(df, col):
    return round(float(sum(parse_amount(v) or 0 for v in df[col])), 2) if len(df) else 0.0


def spend_bridge(parts, loaded):
    raw = sum(_sum_col(p["raw"], p["col"]) for p in parts)
    dup = sum(_sum_col(p["dups"], p["col"]) for p in parts)
    rej = sum(_sum_col(p["rej"], p["col"]) for p in parts)
    steps = [("Total cost in the Google Ads and Meta exports", raw), ("Less: duplicate rows", -dup), ("Less: rows set aside for fixing", -rej)]
    ok = abs(sum(v for _, v in steps) - loaded) < 0.02
    return {"steps": [{"label": k, "amount": round(v, 2)} for k, v in steps], "loaded": round(loaded, 2), "ties_out": bool(ok), "set_aside": round(rej, 2)}


def lead_bridge(raw_n, dup_n, rej_n, leads):
    rep = int(leads.is_repeat.sum())
    steps = [("Rows in the CRM export", raw_n), ("Less: duplicate rows", -dup_n), ("Less: rows set aside for fixing", -rej_n), ("Less: repeat submissions by the same person within 30 days", -rep)]
    return {"steps": [{"label": k, "amount": v} for k, v in steps], "unique_leads": len(leads) - rep, "ties_out": raw_n - dup_n - rej_n - rep == len(leads) - rep}


def run_checks(counts, sbridge, lbridge, leads, ad, as_of, max_reject):
    checks = []

    def add(name, status, detail):
        checks.append({"name": name, "status": status, "detail": detail})

    for src, c in counts.items():
        add(f"{src}: has data", "pass" if c["loaded"] > 0 else "fail", f"{c['loaded']} rows loaded")
        unique = c["raw_rows"] - c["duplicates"]
        rate = c["quarantined"] / unique if unique else 1.0
        add(f"{src}: reject rate under {max_reject:.0%}", "pass" if rate <= max_reject else "fail", f"{c['quarantined']} of {unique} rows set aside ({rate:.1%})")
        add(f"{src}: row counts reconcile", "pass" if c["raw_rows"] == c["loaded"] + c["duplicates"] + c["quarantined"] else "fail",
            f"{c['raw_rows']} in = {c['loaded']} loaded + {c['duplicates']} duplicates + {c['quarantined']} set aside")
    add("ad spend ties back to the exports", "pass" if sbridge["ties_out"] else "fail", f"${sbridge['loaded']:,.2f} loaded; ${sbridge['set_aside']:,.2f} set aside awaiting a fix")
    add("leads reconcile to unique people", "pass" if lbridge["ties_out"] else "fail", f"{lbridge['unique_leads']} unique leads")
    add("lead ids are unique", "pass" if leads.lead_id.is_unique else "fail", "no repeated lead ids")
    uattr = float((leads.channel == "unattributed").mean())
    add("unattributed leads under 15%", "pass" if uattr <= 0.15 else "warn", f"{uattr:.1%} of leads have a source we could not map")
    keys = set(ad.campaign_key)
    paid = leads[leads.channel.isin(PAID) & (leads.is_repeat == 0)]
    miss = float((~paid.campaign_key.isin(keys)).mean()) if len(paid) else 0.0
    add("paid leads matched to an ad campaign (95%+)", "pass" if miss <= 0.05 else "warn", f"{miss:.1%} of paid leads carry a campaign we cannot match")
    gap = (dt.date.fromisoformat(as_of) - max(dt.date.fromisoformat(x) for x in ad.day)).days
    add("ad data is fresh (within 7 days)", "pass" if gap <= 7 else "warn", f"newest ad row is {gap} days old")
    return checks


# ---------------------------------------------------------------- load
def load_db(tmp_path, tables, quarantine, checks, as_of, sources, sql_path):
    if Path(tmp_path).exists():
        os.remove(tmp_path)
    con = sqlite3.connect(tmp_path)
    try:
        with con:
            for name, df in tables.items():
                df.to_sql(name, con, index=False)
            for name, df in quarantine.items():
                (df.astype(str) if len(df) else pd.DataFrame({"reason": []})).to_sql(f"quarantine_{name}", con, index=False)
            pd.DataFrame(checks).to_sql("dq_results", con, index=False)
            pd.DataFrame([{"as_of": as_of, "run_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"), "sources": json.dumps(sources)}]).to_sql("meta", con, index=False)
            con.executescript(Path(sql_path).read_text())
        cur = con.execute("SELECT * FROM v_kpi_headline")
        kpi = dict(zip([d[0] for d in cur.description], cur.fetchone()))
    finally:
        con.close()
    return kpi


def run(raw_dir, db_path, out_dir, as_of=AS_OF_DEFAULT, channel_map="config/channel_map.csv", campaign_aliases="config/campaign_aliases.csv",
        max_reject_rate=0.10, sql_path=None):
    sql_path = sql_path or Path(__file__).resolve().parent.parent / "sql" / "views.sql"
    raw_dir, out_dir = Path(raw_dir), Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    t, clock = {}, time.perf_counter()

    def lap(name):
        nonlocal clock
        now = time.perf_counter()
        t[name] = round((now - clock) * 1000)
        clock = now

    cm = pd.read_csv(channel_map, dtype=str)
    lookup = {norm_text(s): c for s, c in zip(cm.source, cm.channel)}
    alias = {}
    if campaign_aliases and Path(campaign_aliases).exists():
        a = pd.read_csv(campaign_aliases, dtype=str)
        alias = {campaign_key(x): campaign_key(y) for x, y in zip(a.alias, a.campaign)}

    paths = {n: raw_dir / n for n in ("google_ads.csv", "meta_ads.csv", "ga4_sessions.csv", "crm_leads.csv")}
    r_g = read_google(paths["google_ads.csv"])
    r_m = read_csv(paths["meta_ads.csv"], ["reporting starts", "campaign name", "impressions", "link clicks", "amount spent (usd)", "results"], "Meta Ads")
    r_a = read_csv(paths["ga4_sessions.csv"], ["date", "sessionsource", "sessionmedium", "sessioncampaign", "sessions", "engagedsessions", "keyevents"], "GA4")
    r_l = read_csv(paths["crm_leads.csv"], ["lead_id", "created_date", "source", "campaign", "status", "deal_value", "closed_date", "email_hash"], "CRM leads")
    lap("extract")

    g, rej_g, dup_g = clean_ads(r_g, "google_ads", dict(day="day", campaign="campaign", impressions="impressions", clicks="clicks", cost="cost", conv="conversions"), alias)
    m, rej_m, dup_m = clean_ads(r_m, "meta_ads", dict(day="reporting starts", campaign="campaign name", impressions="impressions", clicks="link clicks", cost="amount spent (usd)", conv="results"), alias)
    ga, rej_a, dup_a = clean_ga4(r_a, lookup, alias)
    leads, rej_l, dup_l = clean_leads(r_l, lookup, alias)
    ad = pd.concat([g, m], ignore_index=True)
    lap("clean")

    def cnt(raw, dups, rej, loaded):
        return dict(raw_rows=len(raw), duplicates=len(dups), quarantined=len(rej), loaded=len(loaded))

    counts = {"google_ads": cnt(r_g, dup_g, rej_g, g), "meta_ads": cnt(r_m, dup_m, rej_m, m), "ga4": cnt(r_a, dup_a, rej_a, ga), "leads": cnt(r_l, dup_l, rej_l, leads)}
    sb = spend_bridge([dict(raw=r_g, dups=dup_g, rej=rej_g, col="cost"), dict(raw=r_m, dups=dup_m, rej=rej_m, col="amount spent (usd)")], float(ad.spend.sum()))
    lb = lead_bridge(len(r_l), len(dup_l), len(rej_l), leads)
    checks = run_checks(counts, sb, lb, leads, ad, as_of, max_reject_rate)
    failed = [c for c in checks if c["status"] == "fail"]
    lap("validate")

    quarantine = {"google_ads": rej_g, "meta_ads": rej_m, "ga4": rej_a, "leads": rej_l}
    for name, df in quarantine.items():
        df.to_csv(out_dir / f"quarantine_{name}.csv", index=False)
    sources = {n: sha256(p) for n, p in paths.items()}
    report = {"as_of": as_of, "loaded": False, "counts": counts, "checks": checks, "spend_bridge": sb, "lead_bridge": lb, "sources": sources, "kpis": None}
    if not failed:
        tmp = str(db_path) + ".tmp"
        report["kpis"] = load_db(tmp, {"ad_daily": ad, "sessions_daily": ga, "leads": leads}, quarantine, checks, as_of, sources, sql_path)
        os.replace(tmp, db_path)
        report["loaded"] = True
    lap("load")
    report["timings_ms"] = {**t, "total": sum(t.values())}
    (out_dir / "run_report.json").write_text(json.dumps(report, indent=2, default=str))
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--raw", default="data/raw")
    ap.add_argument("--db", default="data/warehouse.db")
    ap.add_argument("--out", default="out")
    ap.add_argument("--as-of", default=AS_OF_DEFAULT)
    ap.add_argument("--channel-map", default="config/channel_map.csv")
    ap.add_argument("--campaign-aliases", default="config/campaign_aliases.csv")
    ap.add_argument("--max-reject-rate", type=float, default=0.10)
    a = ap.parse_args(argv)
    try:
        rep = run(a.raw, a.db, a.out, a.as_of, a.channel_map, a.campaign_aliases, a.max_reject_rate)
    except SourceError as e:
        print(f"SOURCE ERROR: {e}", file=sys.stderr)
        return 3
    for c in rep["checks"]:
        print(f"[{c['status'].upper():4}] {c['name']}: {c['detail']}")
    print(f"loaded={rep['loaded']} total={rep['timings_ms']['total']} ms")
    return 0 if rep["loaded"] else 2


if __name__ == "__main__":
    sys.exit(main())
