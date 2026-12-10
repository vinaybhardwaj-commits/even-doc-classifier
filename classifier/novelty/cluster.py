"""Group flagged pages: normalised title, then multiset of panel codes. Singletons stay singletons."""
import collections, os, sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from flag import norm_title

def key_for(page):
    t = norm_title(page.get("title") or "")
    ms = tuple(sorted(collections.Counter(c for c in page["votes"].values() if c).items()))
    return t, ms


def cluster(pages):
    """pages: flagged page dicts (id, title, votes). -> {cluster_id: [page ids]}, ids stable: largest first, then key."""
    groups = collections.defaultdict(list)
    for p in pages: groups[key_for(p)].append(p["id"])
    ordered = sorted(groups.items(), key=lambda kv: (-len(kv[1]), kv[0]))
    return {f"C{i:03d}": sorted(ids) for i, (_, ids) in enumerate(ordered, 1)}
