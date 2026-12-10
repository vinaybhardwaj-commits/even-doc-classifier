"""Eval blank.py on data/pages (PDF, one page each) against data/gold2_opus.jsonl.
Gold blank = form_code in BLANK_OR_STRUCK_THROUGH / SEPARATOR_OR_NON_RECORD.
Pixel stage only unless --model (needs the bedrock AWS profile). Prints aggregate numbers only."""
import glob, json, os, sys
sys.path.insert(0, os.path.dirname(__file__))
import blank
ROOT = os.path.join(os.path.dirname(__file__), "..", "data")
GOLD_BLANK = {"BLANK_OR_STRUCK_THROUGH", "SEPARATOR_OR_NON_RECORD"}
gold = {json.loads(l)["id"]: json.loads(l)["form_code"] in GOLD_BLANK for l in open(f"{ROOT}/gold2_opus.jsonl")}
use_model = "--model" in sys.argv
client = blank.make_client() if use_model else None
tp = fp = fn = tn = unsure = n_model = 0
for f in sorted(glob.glob(f"{ROOT}/pages/*.pdf")):
    i = os.path.basename(f)[:-4]; b = open(f, "rb").read()
    r = blank.classify_page(b, 1, client=client, use_model=use_model)
    n_model += r["source"] == "model"
    pred = r["blank"]
    if pred is None: unsure += 1; pred = False   # unresolved counts as not-blank
    tp += pred and gold[i]; fp += pred and not gold[i]; fn += (not pred) and gold[i]; tn += (not pred) and not gold[i]
print(f"pages={len(gold)} gold_blank={sum(gold.values())} tp={tp} fp={fp} fn={fn} tn={tn} "
      f"precision={tp/max(tp+fp,1):.2f} recall={tp/max(tp+fn,1):.2f} unsure_unresolved={unsure} model_calls={n_model}")
