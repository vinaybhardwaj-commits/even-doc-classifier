"""spawn P1 shards (one Function call each, returns at once). usage: python medgemma/r8_p1_spawn.py pool.txt [shard=600] [--limit N]"""
import json, os, sys, modal
os.environ["MG_R7"] = "1"; sys.path.insert(0, os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import run_r7a, run_r5
ids = [l.strip() for l in open(sys.argv[1]) if l.strip()]; sh = int(sys.argv[2]) if len(sys.argv) > 2 and sys.argv[2].isdigit() else 600
if "--limit" in sys.argv: ids = ids[:int(sys.argv[sys.argv.index("--limit") + 1])]
P1 = modal.Cls.from_name("mrd-r8-p1", "P1"); calls = []
for k in range(0, len(ids), sh):
    c = P1().shard.spawn(f"shard_{k // sh:03d}", ids[k:k + sh], run_r5.R5_SYSTEM, run_r7a.guided_schema()); calls.append(dict(shard=k // sh, call=c.object_id, n=len(ids[k:k + sh])))
json.dump(calls, open(os.path.expanduser("~/rcr/medgemma/r8/p1_calls.json"), "w")); print(len(calls), "shards spawned")
