"""CPU inference path: export the trained net to ONNX and time it per page on CPU.
Usage: infer.py export <run_dir> <arch> <hdr 0|1>      (needs torch+timm; loads best.pt, writes model.onnx)
       infer.py time <run_dir> <n_pages> [threads]       (onnxruntime; reads thumbs/hdr from DATA, reports ms/page incl. JPEG decode + resize)
       infer.py check <run_dir> <n_pages>                (onnx logits vs the saved torch logits for the same test pages)"""
import json, sys, time, os, numpy as np
from common import *
S, HW, HH = 512, 640, 120

def letterbox(path, size):
    from PIL import Image
    im = Image.open(path).convert("L"); w, h = im.size; s = min(size[0] / w, size[1] / h)
    im = im.resize((max(1, round(w * s)), max(1, round(h * s))), Image.BILINEAR); c = Image.new("L", size, 255); c.paste(im, (0, 0))
    return ((np.asarray(c, dtype=np.float32) / 255 - 0.5) / 0.25)[None, None]

def export(run, arch, hdr):
    import torch; from model import build
    cl = json.load(open(f"{run}/classes.json")); net = build(arch, len(cl["classes"]), len(cl["l1"]), bool(hdr))
    net.load_state_dict(torch.load(f"{run}/best.pt", map_location="cpu")); net.eval()
    args = (torch.zeros(1, 1, S, S),) + ((torch.zeros(1, 1, HH, HW),) if hdr else ())
    torch.onnx.export(net, args, f"{run}/model.onnx", input_names=["x"] + (["h"] if hdr else []), output_names=["form", "l1"],
                      dynamic_axes={"x": {0: "b"}, "form": {0: "b"}, "l1": {0: "b"}}, opset_version=17)
    print("exported", os.path.getsize(f"{run}/model.onnx") / 1e6, "MB")

def session(run, threads):
    import onnxruntime as ort
    o = ort.SessionOptions(); o.intra_op_num_threads = threads; return ort.InferenceSession(f"{run}/model.onnx", o, providers=["CPUExecutionProvider"])

def feeds(sess, k):
    f = {"x": letterbox(f"{DATA}/thumbs/{k}.jpg", (S, S))}
    if len(sess.get_inputs()) > 1: f["h"] = letterbox(f"{DATA}/hdr/{k}.jpg", (HW, HH))
    return f

def timing(run, n, threads):
    s = session(run, threads); keys = [json.loads(l)["key"] for l, _ in zip(open(f"{DATA}/manifest.jsonl"), range(n + 5))]
    for k in keys[:5]: s.run(None, feeds(s, k))   # warm-up
    t = time.time()
    for k in keys[5:]: s.run(None, feeds(s, k))
    ms = (time.time() - t) / n * 1000; print(json.dumps(dict(threads=threads, pages=n, ms_per_page=round(ms, 1))))

def check(run, n):
    """onnx vs saved torch logits: argmax agreement, max calibrated-confidence diff (T from policy_v2.json), and pages whose decision flips across the 0.991 floor."""
    s = session(run, 4); z = np.load(f"{run}/logits_test.npz"); T = json.load(open(f"{run}/policy_v2.json"))["temperature"]
    def conf(l): e = np.exp((l - l.max()) / T); return float((e / e.sum()).max())
    err = 0; agree = 0; cd = 0; flips = 0
    for i in range(n):
        o = s.run(None, feeds(s, str(z["keys"][i])))[0][0]; t = z["form"][i]
        err = max(err, float(np.abs(o - t).max())); agree += int(o.argmax() == t.argmax())
        a, b = conf(o), conf(t); cd = max(cd, abs(a - b)); flips += int((a >= 0.991) != (b >= 0.991))
    print(json.dumps(dict(pages=n, max_abs_logit_diff=round(err, 3), argmax_agree=agree / n, max_conf_diff=round(cd, 4), decision_flips_at_0p991=flips)))

if __name__ == "__main__":
    c = sys.argv[1]
    if c == "export": export(sys.argv[2], sys.argv[3], int(sys.argv[4]))
    elif c == "time": timing(sys.argv[2], int(sys.argv[3]), int(sys.argv[4]) if len(sys.argv) > 4 else 4)
    else: check(sys.argv[2], int(sys.argv[3]))
