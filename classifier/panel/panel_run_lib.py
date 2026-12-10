import fitz
def jpeg(path):
    pm = fitz.Pixmap(path)
    if pm.alpha: pm = fitz.Pixmap(pm, 0)
    if max(pm.width, pm.height) > 1400:
        f = 1400 / max(pm.width, pm.height); pm = fitz.Pixmap(pm, int(pm.width * f), int(pm.height * f), None)
    return pm.tobytes("jpeg", jpg_quality=80)
