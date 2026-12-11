"""Page images for the model hooks. A provider is any callable sha256 -> [jpeg bytes] (first N pages). LocalPages renders
from (1) pre-rendered PNG pages, (2) a cache dir of JPEGs, (3) the PDF/image object fetched with `fetch(sha) -> bytes`."""
import os


def _jpeg(pm, fitz, maxdim=1280):
    if max(pm.width, pm.height) > maxdim:
        f = maxdim / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    if pm.alpha or pm.n > 3: pm = fitz.Pixmap(fitz.csRGB, pm)
    return pm.tobytes("jpeg", jpg_quality=72)


class LocalPages:
    def __init__(self, cache_dir, pages_dir=None, fetch=None, max_pages=6):
        self.cache_dir, self.pages_dir, self.fetch, self.max_pages = cache_dir, pages_dir, fetch, max_pages
        os.makedirs(cache_dir, exist_ok=True)

    def __call__(self, sha, n=None):
        import fitz
        n = n or self.max_pages
        out = []
        for i in range(n):
            c = f"{self.cache_dir}/{sha}_{i}.jpg"
            if os.path.exists(c): out.append(open(c, "rb").read()); continue
            p = f"{self.pages_dir}/{sha}_{i:04d}.png" if self.pages_dir else None
            if p and os.path.exists(p):
                b = _jpeg(fitz.Pixmap(p), fitz); open(c, "wb").write(b); out.append(b)
            else: break
        if out and (len(out) == n or not self.fetch): return out
        if out and os.path.exists(f"{self.cache_dir}/{sha}_done"): return out
        if not self.fetch: return out
        data = self.fetch(sha); out = []
        try:
            d = fitz.open(stream=data, filetype="pdf")
            for i in range(min(n, d.page_count)): out.append(_jpeg(d[i].get_pixmap(dpi=110), fitz))
        except Exception:
            try: out = [_jpeg(fitz.Pixmap(data), fitz)]
            except Exception: return []
        for i, b in enumerate(out): open(f"{self.cache_dir}/{sha}_{i}.jpg", "wb").write(b)
        open(f"{self.cache_dir}/{sha}_done", "w").write("1")
        return out
