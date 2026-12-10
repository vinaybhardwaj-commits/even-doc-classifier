"""Split a file's pages into documents. Uses even-doc-classifier segment.py when vendored; until then one document per file."""
try:
    from .vendor.segment import segment_pages as _seg   # not present yet
except ImportError:
    _seg = None


def split_documents(pages):
    """pages: list of per-page dicts. Returns list of (first_page, last_page), 1-based inclusive."""
    if _seg:
        return _seg(pages)
    return [(1, len(pages))] if pages else []
