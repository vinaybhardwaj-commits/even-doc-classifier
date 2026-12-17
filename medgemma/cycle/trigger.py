"""(d) Trigger check for the monthly/early training cycle. Reads: state json (last training), harvest summary (trusted count now), the shadow log, the catalogue, a spend ledger.
Triggers: >= 2,000 new trusted labels since the last training; a new hospital or a new form version (catalogue codes not in the last training set / hospital not seen); weekly shadow disagreement > 5% (last 7 days, >= 200 pages);
monthly cadence (>= 30 days since the last continuation, quarterly full retrain >= 90 days). Budget guard: $50/round, $100/month -> action blocked if spent_month + planned > 100.
state.json: {last_train_ts, last_full_retrain_ts, trained_labels (count at last training), trained_codes [..], trained_hospitals [..], spent_month_usd}
usage: python -m cycle.trigger state.json --trusted-summary trusted.jsonl.summary.json --shadow shadow.jsonl [--planned-usd 40] [--hospitals H1 H2]; exit code 0 = nothing to do, 10 = train (continuation), 11 = full retrain, 12 = trigger blocked by budget"""
import argparse, json, os, sys, time
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from cycle import common as C
DAY = 86400
def shadow_rows(path):
    """a shadow log file, or a directory of per-batch logs (gsutil -m cp gs://clinical-infra-mrd-drive-mirror/pipeline/shadow/*.jsonl DIR)"""
    import glob
    if not path or not os.path.exists(path): return []
    return [r for f in (sorted(glob.glob(os.path.join(path, '*.jsonl'))) if os.path.isdir(path) else [path]) for r in C.J(f)]
def check(state, trusted_count, shadow_rows, vocab, hospitals=(), planned_usd=40.0, now=None, min_new=2000, dis_thresh=0.05, min_week=200, month_budget=100.0, round_budget=50.0):
    now = now or time.time(); reasons = []; new = trusted_count - state.get("trained_labels", 0)
    if new >= min_new: reasons.append(f"{new} new trusted labels (>= {min_new})")
    newc = sorted(set(vocab) - set(state.get("trained_codes", [])) - {"UNSURE"})
    if newc: reasons.append(f"{len(newc)} catalogue codes not in the last training set: {newc[:5]}")
    newh = sorted(set(hospitals) - set(state.get("trained_hospitals", [])))
    if newh: reasons.append(f"new hospital(s): {newh}")
    wk = [r for r in shadow_rows if r.get("ts", 0) >= now - 7 * DAY and r.get("answered")]
    if len(wk) >= min_week:
        d = sum(bool(r.get("disagree")) for r in wk) / len(wk)
        if d > dis_thresh: reasons.append(f"weekly shadow disagreement {d:.1%} > {dis_thresh:.0%} over {len(wk)} answered pages")
    age = (now - state.get("last_train_ts", 0)) / DAY
    if age >= 30: reasons.append(f"monthly cadence: {age:.0f} days since the last training")
    full = (now - state.get("last_full_retrain_ts", 0)) / DAY >= 90
    if full: reasons.append("quarterly full retrain due (>= 90 days)")
    planned = 80.0 if full else planned_usd
    blocked = bool(reasons) and (planned > round_budget + (30 if full else 0) or state.get("spent_month_usd", 0) + planned > month_budget)
    action = "none" if not reasons else ("blocked_budget" if blocked else ("full_retrain" if full else "continuation"))
    return dict(action=action, reasons=reasons, new_trusted=new, planned_usd=planned if reasons else 0, spent_month_usd=state.get("spent_month_usd", 0))
if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("state"); ap.add_argument("--trusted-summary", required=True); ap.add_argument("--shadow"); ap.add_argument("--planned-usd", type=float, default=40.0); ap.add_argument("--hospitals", nargs="*", default=[]); a = ap.parse_args()
    r = check(json.load(open(a.state)), json.load(open(a.trusted_summary))["trusted"], shadow_rows(a.shadow), C.codes(), a.hospitals, a.planned_usd)
    print(json.dumps(r, indent=1)); sys.exit({"none": 0, "continuation": 10, "full_retrain": 11, "blocked_budget": 12}[r["action"]])
