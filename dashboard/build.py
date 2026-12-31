"""Builds a single-file static marketing dashboard (inline SVG, no scripts) from the warehouse and run report."""
import datetime as dt
import html
import json
import math
import sqlite3
import sys
from pathlib import Path

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
NAMES = {"google_ads": "Google Ads", "meta_ads": "Meta Ads", "organic_search": "Organic search", "email": "Email",
         "referral": "Referral", "direct": "Direct", "unattributed": "Unattributed"}
W, H, L, R, T, B = 640, 230, 52, 8, 10, 28

CSS = """
:root{--bg:#F6F7F9;--surface:#FFFFFF;--ink:#1A2233;--muted:#57627A;--line:#D9DEE7;--c1:#2D5BA3;--c2:#C2570C;--c3:#198A78;--c4:#7B4FA3;--c5:#7A8599;--warn:#8A5A0B;--warnbg:#F8EBCB;--ok:#1B6B47;--okbg:#DDF0E5;--bad:#A4303F;--badbg:#F7DEE1;color-scheme:light;box-sizing:border-box;padding-top:env(safe-area-inset-top,0px);padding-bottom:env(safe-area-inset-bottom,0px)}
@media (prefers-color-scheme:dark){:root:not([data-theme="light"]){--bg:#0F141C;--surface:#171E29;--ink:#E6EAF0;--muted:#9AA5B8;--line:#2A3342;--c1:#7EA6E6;--c2:#F09A5C;--c3:#4FC4AE;--c4:#B793DC;--c5:#9AA5B8;--warn:#E6BE63;--warnbg:#33290F;--ok:#6FCF9A;--okbg:#17332A;--bad:#F08A96;--badbg:#3A1C21;color-scheme:dark}}
:root[data-theme="dark"]{--bg:#0F141C;--surface:#171E29;--ink:#E6EAF0;--muted:#9AA5B8;--line:#2A3342;--c1:#7EA6E6;--c2:#F09A5C;--c3:#4FC4AE;--c4:#B793DC;--c5:#9AA5B8;--warn:#E6BE63;--warnbg:#33290F;--ok:#6FCF9A;--okbg:#17332A;--bad:#F08A96;--badbg:#3A1C21;color-scheme:dark}
html{scroll-padding-top:env(safe-area-inset-top,0px)}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);font:400 16px/1.55 "Public Sans",system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:760px;margin:0 auto;padding:36px 20px 72px}
h1,h2,h3,dd.n{font-family:"Source Serif 4",Georgia,"Times New Roman",serif;font-weight:600}
h1{font-size:clamp(1.9rem,5.5vw,2.6rem);line-height:1.1;margin:0 0 6px;letter-spacing:-.01em}
h2{font-size:1.4rem;margin:52px 0 4px;line-height:1.2}h3{font-size:1.1rem;margin:28px 0 0}
p{margin:0 0 10px}.muted,.note{color:var(--muted)}.note{font-size:.9rem}
.ledger{display:grid;grid-template-columns:repeat(auto-fit,minmax(210px,1fr));gap:0 28px;margin:26px 0 0}
.ledger div{border-top:2px solid var(--ink);padding:8px 0 16px}
.ledger dt{font-size:.9rem;color:var(--muted)}.ledger dd{margin:0}
.ledger dd.n{font-size:2rem;line-height:1.15;font-variant-numeric:tabular-nums}.ledger dd.s{font-size:.85rem;color:var(--muted)}
figure{margin:14px 0 0}svg{display:block;width:100%;height:auto;overflow:visible}
.grid{stroke:var(--line);stroke-width:1}.ax{fill:var(--muted);font-size:11px}
.s1{fill:var(--c1)}.s2{fill:var(--c2)}.s3{fill:var(--c3)}.s4{fill:var(--c4)}.s5{fill:var(--c5)}
.l1,.l2,.l3,.l4,.l5{fill:none;stroke-width:2.5}.l1{stroke:var(--c1)}.l2{stroke:var(--c2)}.d1{fill:var(--c1)}.d2{fill:var(--c2)}
.key{display:flex;flex-wrap:wrap;gap:6px 18px;font-size:.88rem;color:var(--muted);margin-top:6px}.key i{display:inline-block;width:10px;height:10px;border-radius:2px;margin-right:6px}
table{width:100%;border-collapse:collapse;font-size:.93rem;margin-top:10px}
th,td{text-align:left;padding:7px 10px 7px 0;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:500;color:var(--muted)}td.r,th.r{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
tr.tot td{border-top:2px solid var(--ink);font-weight:600}.wrap{overflow-x:auto}
.pill{display:inline-block;padding:0 8px;border-radius:99px;font-size:.8rem;font-weight:500;white-space:nowrap}
.pass{background:var(--okbg);color:var(--ok)}.warn{background:var(--warnbg);color:var(--warn)}.fail{background:var(--badbg);color:var(--bad)}
dl.defs dt{font-weight:600;margin-top:12px}dl.defs dd{margin:0;color:var(--muted)}
footer{margin-top:48px;padding-top:14px;border-top:1px solid var(--line)}
"""


def q(con, sql):
    cur = con.execute(sql)
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def full(v):
    return f"${v:,.0f}" if v >= 0 else f"-${abs(v):,.0f}"


def usd2(v):
    return "n/a" if v is None else f"${v:,.2f}"


def num(v):
    return f"{v:,.0f}"


def pct(v):
    return "n/a" if v is None else f"{v * 100:.0f}%"


def short_money(v):
    return f"${v / 1e3:,.0f}k" if abs(v) >= 1e3 else f"${v:,.0f}"


def nice(m):
    if m <= 0:
        return 1
    p = 10 ** math.floor(math.log10(m))
    return next(k * p for k in (1, 2, 2.5, 5, 10) if m <= k * p)


def frame(maxv, fmt, ticks=4):
    out = []
    for k in range(ticks + 1):
        y = T + (H - T - B) * (1 - k / ticks)
        out.append(f'<line class="grid" x1="{L}" x2="{W - R}" y1="{y:.1f}" y2="{y:.1f}"/><text class="ax" x="{L - 6}" y="{y + 4:.1f}" text-anchor="end">{fmt(maxv * k / ticks)}</text>')
    return "".join(out)


def chart(labels, series, kind, fmt, title, desc, valfmt=None):
    """series: list of (name, colour index 1-5, values). kind: stack, group or line."""
    n, step = len(labels), (W - L - R) / len(labels)
    valfmt = valfmt or fmt
    if kind == "stack":
        maxv = nice(max(sum((s[2][i] or 0) for s in series) for i in range(n)))
    else:
        maxv = nice(max((v or 0) for s in series for v in s[2]))
    sc = (H - T - B) / maxv
    out = [frame(maxv, fmt)]
    out += [f'<text class="ax" x="{L + i * step + step / 2:.1f}" y="{H - 8}" text-anchor="middle">{lab}</text>' for i, lab in enumerate(labels)]
    if kind == "stack":
        gw = step * 0.72
        for i, lab in enumerate(labels):
            base, x0 = 0, L + i * step + (step - gw) / 2
            for name, idx, vals in series:
                v = vals[i] or 0
                out.append(f'<rect class="s{idx}" x="{x0:.1f}" y="{H - B - base - v * sc:.1f}" width="{gw:.1f}" height="{v * sc:.1f}"><title>{name}, {lab}: {valfmt(v)}</title></rect>')
                base += v * sc
    elif kind == "group":
        gw = step * 0.78
        bw = gw / len(series)
        for i, lab in enumerate(labels):
            x0 = L + i * step + (step - gw) / 2
            for j, (name, idx, vals) in enumerate(series):
                v = vals[i] or 0
                out.append(f'<rect class="s{idx}" x="{x0 + j * bw:.1f}" y="{H - B - v * sc:.1f}" width="{bw - 1:.1f}" height="{v * sc:.1f}"><title>{name}, {lab}: {valfmt(v)}</title></rect>')
    else:
        for name, idx, vals in series:
            pts = [(L + i * step + step / 2, H - B - v * sc, v) for i, v in enumerate(vals) if v is not None]
            out.append(f'<path class="l{idx}" d="' + " ".join(("M" if k == 0 else "L") + f"{x:.1f},{y:.1f}" for k, (x, y, _) in enumerate(pts)) + '"/>')
            out += [f'<circle class="d{idx}" cx="{x:.1f}" cy="{y:.1f}" r="3.2"><title>{name}: {valfmt(v)}</title></circle>' for x, y, v in pts]
    return f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{html.escape(title)}"><title>{html.escape(title)}</title><desc>{html.escape(desc)}</desc>{"".join(out)}</svg>'


def key(series):
    return '<div class="key">' + "".join(f'<span><i style="background:var(--c{i})"></i>{html.escape(n)}</span>' for n, i, _ in series) + "</div>"


def build(db_path, report_path, out_path):
    con = sqlite3.connect(db_path)
    rep = json.loads(Path(report_path).read_text())
    k = q(con, "SELECT * FROM v_kpi_headline")[0]
    cm = q(con, "SELECT * FROM v_channel_monthly ORDER BY month")
    cs = {r["channel"]: r for r in q(con, "SELECT * FROM v_channel_summary")}
    camp = q(con, "SELECT * FROM v_campaign_summary ORDER BY spend DESC")
    pv = q(con, "SELECT * FROM v_platform_vs_crm_monthly ORDER BY month")
    reasons = q(con, "SELECT reason, COUNT(*) AS n FROM (" + " UNION ALL ".join(f"SELECT reason FROM quarantine_{t}" for t in ("google_ads", "meta_ads", "ga4", "leads")) + ") GROUP BY reason ORDER BY n DESC")
    con.close()
    as_of = dt.date.fromisoformat(rep["as_of"])
    months = sorted({r["month"] for r in cm})
    labels = [MONTHS[int(m[5:7]) - 1] for m in months]
    by = lambda ch, f: [next((r[f] for r in cm if r["month"] == m and r["channel"] == ch), 0) or 0 for m in months]

    spend_s = [("Google Ads", 1, by("google_ads", "spend")), ("Meta Ads", 2, by("meta_ads", "spend"))]
    other = [sum(by(c, "leads")[i] for c in ("direct", "referral", "unattributed")) for i in range(len(months))]
    leads_s = [("Google Ads", 1, by("google_ads", "leads")), ("Meta Ads", 2, by("meta_ads", "leads")), ("Organic search", 3, by("organic_search", "leads")),
               ("Email", 4, by("email", "leads")), ("Direct, referral and other", 5, other)]
    cpl = lambda ch: [(s / l if l else None) for s, l in zip(by(ch, "spend"), by(ch, "leads"))]
    cpl_s = [("Google Ads", 1, cpl("google_ads")), ("Meta Ads", 2, cpl("meta_ads"))]
    pv_s = [("Claimed by ad platforms", 4, [r["platform_conv"] or 0 for r in pv]), ("Leads in the CRM", 1, [r["crm_paid_leads"] or 0 for r in pv])]
    pv_labels = [MONTHS[int(r["month"][5:7]) - 1] for r in pv]

    g, m = cs["google_ads"], cs["meta_ads"]
    roas = k["paid_revenue"] / k["spend"]
    ratio = k["platform_conv"] / k["paid_leads"]
    ledger = f"""<dl class="ledger">
<div><dt>Ad spend this year</dt><dd class="n">{full(k['spend'])}</dd><dd class="s">Google Ads {full(g['spend'])}, Meta Ads {full(m['spend'])}</dd></div>
<div><dt>Leads, counting each person once</dt><dd class="n">{num(k['leads'])}</dd><dd class="s">{num(k['paid_leads'])} came from paid ads</dd></div>
<div><dt>Cost per paid lead</dt><dd class="n">{usd2(k['paid_cpl'])}</dd><dd class="s">Google Ads {usd2(g['cpl'])}, Meta Ads {usd2(m['cpl'])}</dd></div>
<div><dt>Return on ad spend</dt><dd class="n">{roas:.1f}x</dd><dd class="s">Revenue won from paid leads, divided by spend</dd></div>
<div><dt>Cost per won deal</dt><dd class="n">{full(k['spend'] / k['paid_won'])}</dd><dd class="s">{num(k['paid_won'])} deals won from paid leads</dd></div>
<div><dt>Platform claims per CRM lead</dt><dd class="n">{ratio:.1f}x</dd><dd class="s">{num(k['platform_conv'])} claimed, {num(k['paid_leads'])} in the CRM</dd></div></dl>"""

    floor = 0.05 * k["spend"]
    big = [c for c in camp if c["spend"] >= floor and c["cpl"] is not None]
    lo, hi = min(big, key=lambda c: c["cpl"]), max(big, key=lambda c: c["cpl"])
    bestr, worstr = max(big, key=lambda c: c["roas"]), min(big, key=lambda c: c["roas"])
    takeaway = (f"Among campaigns with at least 5% of spend, {lo['campaign']} has the lowest cost per lead ({usd2(lo['cpl'])}) and {hi['campaign']} the highest ({usd2(hi['cpl'])}). "
                f"{bestr['campaign']} returns {bestr['roas']:.1f}x and {worstr['campaign']} returns {worstr['roas']:.1f}x so far.")
    crow = "".join(
        f'<tr><td>{html.escape(NAMES[c["platform"]])}</td><td>{html.escape(c["campaign"])}</td><td class="r">{full(c["spend"])}</td><td class="r">{num(c["leads"])}</td>'
        f'<td class="r">{usd2(c["cpl"])}</td><td class="r">{num(c["won"])}</td><td class="r">{full(c["revenue"])}</td>'
        f'<td class="r">{c["roas"]:.1f}x{" <span class=&quot;pill warn&quot;>under 1x</span>" if c["roas"] < 1 else ""}</td></tr>'.replace("&quot;", '"') for c in camp)
    chrow = ""
    for ch in sorted(cs.values(), key=lambda r: -r["leads"]):
        qual = ch["sql_leads"] / ch["leads"] if ch["leads"] else None
        per100 = f"{100 * ch['leads'] / ch['sessions']:.1f}" if ch["sessions"] else "n/a"
        chrow += (f'<tr><td>{NAMES[ch["channel"]]}</td><td class="r">{num(ch["sessions"])}</td><td class="r">{num(ch["leads"])}</td><td class="r">{per100}</td>'
                  f'<td class="r">{pct(qual)}</td><td class="r">{num(ch["won"])}</td><td class="r">{full(ch["revenue"])}</td></tr>')

    cnt = "".join(f'<tr><td>{n}</td><td class="r">{c["raw_rows"]:,}</td><td class="r">{c["duplicates"]}</td><td class="r">{c["quarantined"]}</td><td class="r">{c["loaded"]:,}</td></tr>' for n, c in rep["counts"].items())
    chk = "".join(f'<tr><td>{html.escape(c["name"])}</td><td>{html.escape(c["detail"])}</td><td><span class="pill {c["status"]}">{c["status"]}</span></td></tr>' for c in rep["checks"])
    sb, lb = rep["spend_bridge"], rep["lead_bridge"]
    sbr = "".join(f'<tr><td>{html.escape(s["label"])}</td><td class="r">{usd2(s["amount"])}</td></tr>' for s in sb["steps"]) + f'<tr class="tot"><td>Ad spend on the dashboard</td><td class="r">{usd2(sb["loaded"])}</td></tr>'
    lbr = "".join(f'<tr><td>{html.escape(s["label"])}</td><td class="r">{s["amount"]:,}</td></tr>' for s in lb["steps"]) + f'<tr class="tot"><td>Unique leads on the dashboard</td><td class="r">{lb["unique_leads"]:,}</td></tr>'
    rsn = "".join(f'<tr><td>{html.escape(r["reason"])}</td><td class="r">{r["n"]}</td></tr>' for r in reasons)

    body = f"""<main>
<h1>Northwind Services: marketing scoreboard</h1>
<p class="muted">Figures as of {as_of.day} {as_of.strftime('%B %Y')}, rebuilt from Google Ads, Meta Ads, Google Analytics and CRM exports in {rep['timings_ms']['total'] / 1000:.1f} seconds. This is synthetic sample data.</p>
{ledger}
<p class="note" style="margin-top:14px">Leads from the last two months may still close, so return on ad spend for recent campaigns is understated.</p>
<h2>Where the money goes</h2>
<figure>{chart(labels, spend_s, "stack", short_money, "Ad spend by month", "Stacked bars of Google Ads and Meta Ads spend for each month.", full)}{key(spend_s)}</figure>
<h2>Where leads come from</h2>
<p class="muted">Each person is counted once, even if they filled in a form twice.</p>
<figure>{chart(labels, leads_s, "stack", num, "Leads by month and channel", "Stacked bars of leads per month by channel.", num)}{key(leads_s)}</figure>
<h2>Cost per lead</h2>
<figure>{chart(labels, cpl_s, "line", lambda v: f"${v:,.0f}", "Cost per lead by month", "Lines of cost per lead for Google Ads and Meta Ads.", usd2)}{key(cpl_s)}</figure>
<h2>Which campaigns earn their budget</h2>
<p>{html.escape(takeaway)}</p>
<div class="wrap"><table><thead><tr><th>Platform</th><th>Campaign</th><th class="r">Spend</th><th class="r">Leads</th><th class="r">Cost per lead</th><th class="r">Won</th><th class="r">Revenue won</th><th class="r">Return</th></tr></thead><tbody>{crow}</tbody></table></div>
<p class="note">Brand search reaches people already looking for the company, so some of its leads would have arrived anyway.</p>
<h2>How each channel converts</h2>
<div class="wrap"><table><thead><tr><th>Channel</th><th class="r">Sessions</th><th class="r">Leads</th><th class="r">Leads per 100 sessions</th><th class="r">Qualified</th><th class="r">Won</th><th class="r">Revenue won</th></tr></thead><tbody>{chrow}</tbody></table></div>
<h2>What the ad platforms claim and what the CRM records</h2>
<p class="muted">Ad platforms count their own conversions. The CRM counts people who became leads.</p>
<figure>{chart(pv_labels, pv_s, "group", num, "Platform conversions against CRM leads", "Grouped bars per month comparing conversions claimed by ad platforms with paid leads in the CRM.", num)}{key(pv_s)}</figure>
<h2>Is the data trustworthy?</h2>
<p class="muted">Every row from every file is accounted for: loaded, removed as a duplicate, or set aside for someone to fix.</p>
<div class="wrap"><table><thead><tr><th>Source</th><th class="r">Rows in</th><th class="r">Duplicates removed</th><th class="r">Set aside</th><th class="r">Loaded</th></tr></thead><tbody>{cnt}</tbody></table></div>
<div class="wrap"><table><thead><tr><th>Step</th><th class="r">Ad spend</th></tr></thead><tbody>{sbr}</tbody></table></div>
<div class="wrap"><table><thead><tr><th>Step</th><th class="r">Leads</th></tr></thead><tbody>{lbr}</tbody></table></div>
<div class="wrap"><table><thead><tr><th>Check</th><th>Result</th><th>Status</th></tr></thead><tbody>{chk}</tbody></table></div>
<h3>Rows waiting for a fix</h3>
<div class="wrap"><table><thead><tr><th>Problem</th><th class="r">Rows</th></tr></thead><tbody>{rsn}</tbody></table></div>
<h2>How each number is defined</h2>
<dl class="defs">
<dt>Lead</dt><dd>A person in the CRM, counted once. A repeat submission by the same person within 30 days is not counted again.</dd>
<dt>Channel</dt><dd>Taken from the lead's source in the CRM through <code>config/channel_map.csv</code>. Each lead belongs to one channel (last known source).</dd>
<dt>Cost per lead</dt><dd>Ad spend divided by CRM leads attributed to that platform or campaign.</dd>
<dt>Return on ad spend</dt><dd>Deal value of won leads divided by ad spend, by the month the lead was created.</dd>
<dt>Qualified</dt><dd>Leads whose status is SQL or won.</dd>
<dt>Claimed by ad platforms</dt><dd>The Conversions column in Google Ads and Results column in Meta Ads.</dd>
</dl>
<footer class="note">Built from <code>data/warehouse.db</code> by <code>dashboard/build.py</code>.</footer>
</main>"""
    head = ('<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">'
            '<title>Marketing scoreboard: ad spend, leads and return</title>'
            '<meta name="claude:search" content="Marketing performance dashboard built from synthetic Google Ads, Meta Ads, Google Analytics and CRM exports. Shows ad spend, unique leads by channel, cost per lead, campaign return on ad spend, how platform-claimed conversions differ from CRM leads, and a data-quality section.">'
            '<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Public+Sans:wght@400;500&family=Source+Serif+4:opsz,wght@8..60,600&display=swap">'
            f'<style>{CSS}</style></head><body>')
    Path(out_path).parent.mkdir(parents=True, exist_ok=True)
    Path(out_path).write_text(head + body + "</body></html>")
    return out_path


if __name__ == "__main__":
    a = sys.argv[1:4]
    db, rep, out = a + ["data/warehouse.db", "out/run_report.json", "dist/dashboard.html"][len(a):]
    print(build(db, rep, out))
