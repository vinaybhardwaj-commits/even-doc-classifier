"""Count how many pages the reader-A runaway guard (loopguard.runaway) flags on stored raw outputs, vs pages whose CER > 100% (true runaways) and flagged pages that were fine (CER <= 50%).
python medgemma/runaway_count.py <raw.jsonl> <scores.json>   (raw: id/raw/finish rows as written by run_kn100.py; scores: its summary+rows file). No page text is printed."""
import sys, json, collections
sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.abspath(__file__)))
import loopguard
raw = {r["id"]: r for r in map(json.loads, open(sys.argv[1]))}
rows = {r["id"]: r for r in json.load(open(sys.argv[2]))["rows"]}
why = collections.Counter(); runaway = caught = fp = flagged = 0
for i, r in rows.items():
    x = raw.get(i)
    if not x: continue
    w = loopguard.runaway(x["raw"], x.get("finish")); bad = r["cer"] > 1.0
    flagged += bool(w); runaway += bad; caught += bool(w) and bad; fp += bool(w) and r["cer"] <= 0.5
    if w: why[w] += 1
print(json.dumps(dict(pages=len(rows), cer_over_100=runaway, flagged=flagged, flagged_and_over_100=caught, flagged_but_cer_le_50=fp, reasons=dict(why))))
