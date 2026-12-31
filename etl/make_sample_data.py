"""Generates synthetic, deliberately messy marketing exports (Google Ads, Meta Ads, GA4, CRM leads).

All data is fake. Defects are injected at known counts so the pipeline can be checked against ground truth.
Assumption baked into the sample: ad platforms report more conversions than the CRM records as leads.
"""
import argparse
import csv
import datetime as dt
import math
import random
import re
from pathlib import Path

AS_OF = dt.date(2026, 12, 28)
START = dt.date(2026, 1, 1)

# name, platform, daily spend, cpc, ctr, lead rate (clicks to CRM lead), win rate, first month, last month
CAMPAIGNS = [
    ("Brand Search", "google_ads", 25, 0.9, 0.09, 0.045, 0.14, 1, 12),
    ("Spring Promo - Search", "google_ads", 70, 2.4, 0.04, 0.028, 0.08, 2, 5),
    ("Competitor Search", "google_ads", 55, 3.8, 0.025, 0.015, 0.06, 1, 12),
    ("Remarketing Display", "google_ads", 30, 0.7, 0.006, 0.006, 0.05, 3, 12),
    ("Autumn Offer - Search", "google_ads", 65, 2.6, 0.04, 0.027, 0.09, 9, 12),
    ("Lead Form - Prospecting", "meta_ads", 60, 1.6, 0.012, 0.035, 0.05, 1, 12),
    ("Spring Promo - Lookalike", "meta_ads", 45, 1.4, 0.011, 0.03, 0.06, 2, 5),
    ("Retargeting - Website Visitors", "meta_ads", 25, 0.9, 0.02, 0.02, 0.10, 2, 12),
    ("Webinar Signup", "meta_ads", 35, 1.1, 0.015, 0.05, 0.04, 6, 11),
]
UNPAID = {"organic_search": (1.6, 0.10), "direct": (0.8, 0.08), "email": (0.7, 0.12), "referral": (0.5, 0.25)}
CRM_SOURCE = {
    "google_ads": ["google", "Google Ads", "google / cpc", "GOOGLE", "adwords"],
    "meta_ads": ["facebook", "Facebook Ads", "fb", "Meta", "instagram"],
    "organic_search": ["google organic", "Organic Search", "seo", "bing organic"],
    "email": ["newsletter", "Email", "email campaign"],
    "referral": ["referral", "Partner referral", "Referral"],
    "direct": ["direct", "Website", "(direct)"],
}
GA4_SOURCE = {"google_ads": ["google", "Google"], "meta_ads": ["facebook", "Facebook", "fb", "m.facebook.com", "meta"]}


def slug(name):
    return re.sub(r"-+", "-", re.sub(r"[^a-z0-9]+", "-", name.lower())).strip("-")


def utm_variant(name, rng):
    s = slug(name)
    return rng.choice([s, s.replace("-", "_"), s.title(), s.upper().replace("-", "_")])


def _g_date(d):
    return f"{d.strftime('%b')} {d.day}, {d.year}"


def _outcome(lead, rng):
    age = (AS_OF - lead["created"]).days
    if age < 7:
        return "New", None, None
    r = rng.random()
    if r < lead["win"]:
        closed = lead["created"] + dt.timedelta(days=rng.randint(7, 50))
        if closed <= AS_OF:
            return "Won", closed, round(rng.lognormvariate(7.0, 0.6), 2)
        return "SQL", None, None
    if r < lead["win"] + 0.20:
        return "SQL", None, None
    if r < lead["win"] + 0.38:
        return "MQL", None, None
    return "Lost", None, None


def generate(out_dir, seed=42, days=361):
    rng = random.Random(seed)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    last = START + dt.timedelta(days=days - 1)
    google, meta, ga4, leads = [], [], [], []

    def new_leads(n, d, channel, campaign, win):
        for _ in range(n):
            leads.append(dict(created=d, channel=channel, campaign=campaign, win=win, email=f"{rng.getrandbits(40):010x}", kind="base"))

    for k in range(days):
        d = START + dt.timedelta(days=k)
        wf = 0.7 if d.weekday() >= 5 else 1.0
        for name, platform, base, cpc, ctr, lr, win, m0, m1 in CAMPAIGNS:
            if not m0 <= d.month <= m1:
                continue
            spend = round(base * (0.8 + 0.4 * rng.random()) * wf, 2)
            clicks = max(1, int(spend / cpc * (0.85 + 0.3 * rng.random())))
            impressions = int(clicks / ctr * (0.9 + 0.2 * rng.random()))
            mu = clicks * lr
            n = max(0, round(rng.gauss(mu, math.sqrt(mu + 0.01))))
            new_leads(n, d, platform, name, win)
            sessions = int(clicks * (0.8 + 0.1 * rng.random()))
            med = "cpc" if platform == "google_ads" else "paid_social"
            ga4.append([d.strftime("%Y%m%d"), rng.choice(GA4_SOURCE[platform]), med, utm_variant(name, rng), sessions, int(sessions * (0.5 + 0.2 * rng.random())), int(round(n * 1.05))])
            if platform == "google_ads":
                google.append([_g_date(d), name, f"{impressions:,}", f"{clicks:,}", f"{spend:,.2f}", f"{n * (1.15 + 0.35 * rng.random()):.1f}"])
            else:
                meta.append([d.isoformat(), name, impressions, clicks, spend, int(round(n * (1.2 + 0.5 * rng.random())))])
        for ch, (rate, win) in UNPAID.items():
            n = max(0, round(rng.gauss(rate, math.sqrt(rate))))
            camp = "monthly-newsletter" if ch == "email" else ""
            new_leads(n, d, ch, camp, win)
            base_s = {"organic_search": 55, "direct": 40, "referral": 12, "email": 25 if d.weekday() == 1 else 0}[ch]
            if base_s:
                s = max(1, int(rng.gauss(base_s, base_s * 0.25)))
                src, med, cmp_ = {"organic_search": ("google", "organic", "(organic)"), "direct": ("(direct)", "(none)", "(not set)"),
                                  "referral": ("partner-site.com", "referral", "(not set)"), "email": ("newsletter", "email", "monthly-newsletter")}[ch]
                ga4.append([d.strftime("%Y%m%d"), src, med, cmp_, s, int(s * 0.6), n])

    # repeat submissions: same person fills in a form again within 20 days
    originals = rng.sample([i for i, l in enumerate(leads) if (last - l["created"]).days > 25], 25)
    for i in originals:
        o = leads[i]
        ch = rng.choice(["direct", "organic_search", "email"])
        leads.append(dict(created=o["created"] + dt.timedelta(days=rng.randint(1, 20)), channel=ch, campaign="monthly-newsletter" if ch == "email" else "",
                          win=UNPAID[ch][1], email=o["email"], kind="repeat"))
    leads.sort(key=lambda l: l["created"])
    pool = [i for i, l in enumerate(leads) if l["kind"] == "base" and leads[i]["email"] not in {leads[j]["email"] for j in originals}]
    rng.shuffle(pool)
    take = lambda k: [pool.pop() for _ in range(k)]
    bad_date, closed_before, won_no_value, podcast = take(3), take(2), take(2), take(6)
    g_pool = [i for i in pool if leads[i]["campaign"] == "Spring Promo - Search"]
    alias_rows = g_pool[:15]
    unmapped = [i for i in pool if leads[i]["channel"] == "google_ads" and i not in alias_rows][:4]

    rows = []
    for idx, l in enumerate(leads):
        status, closed, value = _outcome(l, rng)
        src = rng.choice(CRM_SOURCE[l["channel"]])
        utm = utm_variant(l["campaign"], rng) if l["campaign"] and l["channel"] in ("google_ads", "meta_ads") else l["campaign"]
        created = l["created"]
        created_s = created.isoformat() if rng.random() < 0.9 else created.strftime("%m/%d/%Y")
        if idx in bad_date:
            created_s = "TBD"
        if idx in closed_before:
            status, closed, value = "Won", created - dt.timedelta(days=3), 500.0
        if idx in won_no_value:
            status, closed, value = "Won", min(AS_OF, created + dt.timedelta(days=10)), None
        if idx in podcast:
            src, utm = "Podcast ad", ""
        if idx in alias_rows:
            utm = "springpromo-search"
        if idx in unmapped:
            utm = "summer-sale-test"
        val = "" if value is None else (value if rng.random() < 0.8 else f"${value:,.2f}")
        rows.append([f"L-{100001 + idx}", created_s, src, utm, rng.choice([status, status.upper(), status.lower()]), val, closed.isoformat() if closed else "", l["email"]])

    dup = lambda seq, k: [seq.insert(rng.randrange(len(seq) + 1), list(r)) for r in rng.sample(list(seq), k)]
    g_bad = rng.sample(range(len(google)), 3)
    for i in g_bad:
        google[i][4] = "--"
    m_bad = rng.sample(range(len(meta)), 2)
    for i in m_bad:
        meta[i][2] = ""
    a_bad = rng.sample(range(len(ga4)), 3)
    for i in a_bad:
        ga4[i][0] = "(not set)"
    dup(google, 8), dup(meta, 6), dup(ga4, 4), dup(rows, 10)

    with open(out / "google_ads.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Campaign performance report"])
        w.writerow([f"{_g_date(START)} - {_g_date(last)}"])
        w.writerow([])
        w.writerow(["Day", "Campaign", "Impressions", "Clicks", "Cost", "Conversions"])
        w.writerows(google)
        w.writerow(["Total: account", "", "", "", "", ""])
    with open(out / "meta_ads.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["Reporting starts", "Campaign name", "Impressions", "Link clicks", "Amount spent (USD)", "Results"])
        w.writerows(meta)
    with open(out / "ga4_sessions.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "sessionSource", "sessionMedium", "sessionCampaign", "sessions", "engagedSessions", "keyEvents"])
        w.writerows(ga4)
    with open(out / "crm_leads.csv", "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["lead_id", "created_date", "source", "campaign", "status", "deal_value", "closed_date", "email_hash"])
        w.writerows(rows)

    return {
        "google_ads": {"duplicates": 8, "quarantined": 3},
        "meta_ads": {"duplicates": 6, "quarantined": 2},
        "ga4": {"duplicates": 4, "quarantined": 3},
        "leads": {"duplicates": 10, "quarantined": len(bad_date) + len(closed_before) + len(won_no_value), "repeat_submissions": 25,
                  "unattributed": len(podcast), "alias_resolved": len(alias_rows), "unmapped_campaign": len(unmapped)},
    }


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("out_dir")
    ap.add_argument("--seed", type=int, default=42)
    ap.add_argument("--days", type=int, default=361)
    a = ap.parse_args()
    print(generate(a.out_dir, a.seed, a.days))
