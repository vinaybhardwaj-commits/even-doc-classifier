"""CPU student first pass for tier-2 pages (default OFF). predict(png_path) -> (form_code, confidence)."""
import json, os

DEFAULT_THRESHOLD = 0.991
SIZE = 512


def load_thresholds(path):
    """json {"default": 0.991, "family": {FAMILY: t}}; missing file/None -> defaults."""
    if not path: return {"default": DEFAULT_THRESHOLD, "family": {}}
    d = json.load(open(path))
    return {"default": float(d.get("default", DEFAULT_THRESHOLD)), "family": {k: float(v) for k, v in (d.get("family") or {}).items()}}


class StudentGate:
    def __init__(self, predict, thresholds=None, family_of=None):
        self.predict, self.family_of = predict, family_of or {}
        t = thresholds or {}
        self.default = float(t.get("default", DEFAULT_THRESHOLD)); self.family = dict(t.get("family") or {})

    def threshold(self, form_code):
        return self.family.get(self.family_of.get(form_code), self.default)

    def decide(self, png_path):
        """-> {"form_code", "conf", "decided"}. RARE_* predictions never decide; below-threshold predictions never decide."""
        code, conf = self.predict(png_path); conf = float(conf)
        ok = bool(code) and not str(code).startswith("RARE_") and conf >= self.threshold(code)
        return {"form_code": code, "conf": conf, "decided": ok}


def onnx_predictor(run_dir):
    """Real predictor: onnxruntime model.onnx + classes.json, 512x512 letterboxed gray, softmax with temperature from calibration.json (if any)."""
    import numpy as np
    import onnxruntime as ort
    from PIL import Image
    classes = json.load(open(os.path.join(run_dir, "classes.json")))
    if isinstance(classes, dict): classes = [classes[k] for k in sorted(classes, key=int)]
    T = 1.0; cal = os.path.join(run_dir, "calibration.json")
    if os.path.exists(cal):
        c = json.load(open(cal)); T = float(c.get("temperature", c.get("T", 1.0)))
    sess = ort.InferenceSession(os.path.join(run_dir, "model.onnx"), providers=["CPUExecutionProvider"])
    inp = sess.get_inputs()[0]; chans = inp.shape[1] if len(inp.shape) == 4 and isinstance(inp.shape[1], int) else 1

    def predict(path):
        im = Image.open(path).convert("L"); w, h = im.size; s = SIZE / max(w, h)
        im = im.resize((max(1, round(w * s)), max(1, round(h * s))))
        canvas = Image.new("L", (SIZE, SIZE), 255); canvas.paste(im, ((SIZE - im.size[0]) // 2, (SIZE - im.size[1]) // 2))
        x = np.asarray(canvas, dtype=np.float32)[None, None] / 255.0
        if chans == 3: x = np.repeat(x, 3, axis=1)
        z = sess.run(None, {inp.name: x})[0][0].astype(np.float64) / T
        e = np.exp(z - z.max()); p = e / e.sum(); k = int(p.argmax())
        return classes[k], float(p[k])
    return predict
