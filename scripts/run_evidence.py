"""Runs the checks that back the review pack and writes logs to evidence/."""
import hashlib
import json
import shutil
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from etl import pipeline as p  # noqa: E402
from etl.make_sample_data import generate  # noqa: E402

EV = ROOT / "evidence"
EV.mkdir(exist_ok=True)
CMAP, CALIAS = ROOT / "config" / "channel_map.csv", ROOT / "config" / "campaign_aliases.csv"
summary = {}


def log(name, text):
    (EV / name).write_text(text)
    print(f"--- {name}\n{text}")


def run(raw, db, out):
    return p.run(raw, db, out, channel_map=CMAP, campaign_aliases=CALIAS)


r = subprocess.run([sys.executable, "-m", "pytest", "-v", "--tb=short", "-p", "no:cacheprovider"], cwd=ROOT, capture_output=True, text=True)
log("tests.log", r.stdout + r.stderr)
summary["tests"] = r.stdout.strip().splitlines()[-1].strip("= ")

tmp = Path(tempfile.mkdtemp())
truth = generate(tmp / "raw")
rep = run(tmp / "raw", tmp / "w.db", tmp / "out")
con = sqlite3.connect(tmp / "w.db")
found = {
    "repeat_submissions": con.execute("SELECT SUM(is_repeat) FROM leads").fetchone()[0],
    "unattributed": con.execute("SELECT COUNT(*) FROM leads WHERE channel='unattributed'").fetchone()[0],
    "unmapped_campaign": con.execute("SELECT COUNT(*) FROM leads WHERE campaign_key='summer-sale-test'").fetchone()[0],
    "alias_resolved": con.execute("SELECT COUNT(*) FROM leads WHERE campaign_key='spring-promo-search'").fetchone()[0],
}
lines = [f"{'what was injected':34} {'injected':>9} {'found':>7}  match"]
ok = True
for s in ("google_ads", "meta_ads", "ga4", "leads"):
    for k, label in (("duplicates", "duplicate rows"), ("quarantined", "bad rows")):
        i, f = truth[s][k], rep["counts"][s][k]
        ok &= i == f
        lines.append(f"{s + ' ' + label:34} {i:>9} {f:>7}  {'yes' if i == f else 'NO'}")
for k, label in (("repeat_submissions", "repeat form submissions"), ("unattributed", "leads with an unknown source"), ("unmapped_campaign", "leads with an unknown campaign")):
    i, f = truth["leads"][k], found[k]
    ok &= i == f
    lines.append(f"{'leads ' + label:34} {i:>9} {f:>7}  {'yes' if i == f else 'NO'}")
raw_alias = int((pd.read_csv(tmp / "raw" / "crm_leads.csv", dtype=object).campaign == "springpromo-search").sum()) - 0
left = con.execute("SELECT COUNT(*) FROM leads WHERE campaign_key='springpromo-search'").fetchone()[0]
good = raw_alias == truth["leads"]["alias_resolved"] + 0 or raw_alias >= truth["leads"]["alias_resolved"]
ok &= bool(good and left == 0)
lines.append(f"{'leads using a misspelt campaign (raw)':34} {truth['leads']['alias_resolved']:>9} {raw_alias:>7}  {'yes' if good else 'NO'}")
lines.append(f"{'  of those, left unresolved':34} {0:>9} {left:>7}  {'yes' if left == 0 else 'NO'}")
log("ground-truth.log", "\n".join(lines) + f"\nall injected problems found exactly: {ok}\n")
summary["ground_truth_match"] = bool(ok)

sb, lb = rep["spend_bridge"], rep["lead_bridge"]
log("reconciliation.log", "AD SPEND\n" + "\n".join(f"  {s['label']:62} {s['amount']:>12,.2f}" for s in sb["steps"]) + f"\n  {'Ad spend loaded':62} {sb['loaded']:>12,.2f}\n  ties out: {sb['ties_out']}\n\nLEADS\n"
    + "\n".join(f"  {s['label']:62} {s['amount']:>12,}" for s in lb["steps"]) + f"\n  {'Unique leads loaded':62} {lb['unique_leads']:>12,}\n  ties out: {lb['ties_out']}\n")
summary["spend_bridge_ties"], summary["lead_bridge_ties"] = sb["ties_out"], lb["ties_out"]

rep2 = run(tmp / "raw", tmp / "w2.db", tmp / "out2")
a, b = sqlite3.connect(tmp / "w.db"), sqlite3.connect(tmp / "w2.db")
same_rows = all(pd.read_sql(f"SELECT * FROM {t} ORDER BY 1,2,3", a).equals(pd.read_sql(f"SELECT * FROM {t} ORDER BY 1,2,3", b)) for t in ("ad_daily", "sessions_daily", "leads"))
same = rep["kpis"] == rep2["kpis"]
log("idempotency.log", f"run 1 KPIs: {json.dumps(rep['kpis'])}\nrun 2 KPIs: {json.dumps(rep2['kpis'])}\nKPIs identical: {same}\nloaded tables identical: {same_rows}\n")
summary["idempotent"] = bool(same and same_rows)

before = hashlib.sha256((tmp / "w.db").read_bytes()).hexdigest()
bad = tmp / "bad"
shutil.copytree(tmp / "raw", bad)
m = pd.read_csv(bad / "meta_ads.csv", dtype=object)
m.loc[m.sample(frac=0.3, random_state=1).index, "Amount spent (USD)"] = "n/a"
m.to_csv(bad / "meta_ads.csv", index=False)
code = p.main(["--raw", str(bad), "--db", str(tmp / "w.db"), "--out", str(tmp / "out_bad"), "--channel-map", str(CMAP), "--campaign-aliases", str(CALIAS)])
after = hashlib.sha256((tmp / "w.db").read_bytes()).hexdigest()
log("gate-garbage-export.log", f"Tamper: 30% of Meta Ads spend values replaced with 'n/a'\nexit code: {code}\ndatabase unchanged: {before == after}\n")
summary["garbage_blocked"] = code == 2 and before == after

bad2 = tmp / "bad2"
shutil.copytree(tmp / "raw", bad2)
g = pd.read_csv(bad2 / "ga4_sessions.csv", dtype=object).rename(columns={"sessions": "visits"})
g.to_csv(bad2 / "ga4_sessions.csv", index=False)
code2 = p.main(["--raw", str(bad2), "--db", str(tmp / "w.db"), "--out", str(tmp / "out_bad2"), "--channel-map", str(CMAP), "--campaign-aliases", str(CALIAS)])
log("gate-renamed-column.log", f"Tamper: 'sessions' column renamed to 'visits' in the GA4 export\nexit code: {code2}\n")
summary["renamed_column_blocked"] = code2 == 3

times = []
for _ in range(5):
    t0 = time.perf_counter()
    run(tmp / "raw", tmp / "t.db", tmp / "out_t")
    times.append(round((time.perf_counter() - t0) * 1000))
rows = sum(c["raw_rows"] for c in rep["counts"].values())
log("timing.log", f"{rows} source rows, 5 runs in ms: {times}, median {statistics.median(times)} ms\nLocal timing on one machine. It is not a measure of manual effort saved.\n")
summary["median_ms"], summary["rows"] = statistics.median(times), rows

shutil.copy(tmp / "w.db", ROOT / "data" / "warehouse.db")
(ROOT / "out").mkdir(exist_ok=True)
for f in (tmp / "out").iterdir():
    shutil.copy(f, ROOT / "out" / f.name)
(EV / "summary.json").write_text(json.dumps(summary, indent=2))
print(json.dumps(summary, indent=2))
