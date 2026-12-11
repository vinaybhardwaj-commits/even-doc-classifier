"""Stage `novelty`: unknown printed titles grouped with counts, samples, vendors. Never edits the catalogue."""
import collections, json, os
from .config import read_jsonl
from . import catalogue_learn, learning, ledger as LG


def run(ctx, backends=None, confirm=None, images=None, client=None, **_):
    from classifier.pipeline import common as C, stages as S
    P = C.Paths(ctx.work, ctx.hospital)
    vendor = {r["sha256"]: r.get("vendor") for r in read_jsonl(ctx.ingest_manifest)}
    asked = ctx.max_usd > 0 and getattr(ctx, "novelty_proposals", False)
    confirmer = confirm or getattr(ctx, "novelty_confirm", None)
    # build the paid Opus client only when there is money left in the run ledger and a confirmer to pair it with
    if asked and client is None and confirmer is not None and LG.sync(ctx).remaining() > 0:
        from .classify import make_backends
        be = backends or make_backends(ctx, paid=True)
        client = client or be.proposal_client()
    with catalogue_learn.use(ctx): groups = S.unknown_titles(P)
    proposals = {r.get("raw_title"): r for r in C.read_jsonl(P.proposals) if r.get("raw_title")}
    items = []
    for t, (ids, codes) in sorted(groups.items(), key=lambda kv: (-len(kv[1][0]), kv[0])):
        v = collections.Counter(vendor.get(C.split_id(i)[0]) or "unknown" for i in ids)
        items.append({"title": t, "pages": len(ids), "sample_ids": ids[:4], "vendors": dict(v.most_common()), "model_codes": codes, "proposal": proposals.get(t)})
    rep = {"hospital": ctx.hospital, "unknown_titles": len(items), "pages": sum(i["pages"] for i in items), "proposals_requested": asked, "items": items}
    os.makedirs(os.path.dirname(ctx.novelty_report), exist_ok=True)
    tmp = ctx.novelty_report + ".tmp"; json.dump(rep, open(tmp, "w"), indent=1); os.replace(tmp, ctx.novelty_report)
    ctx.log(f"novelty: {len(items)} unknown titles")
    learned = catalogue_learn.learn(ctx, C, P, client=client if asked else None, confirm=confirm, images=images)
    rep["catalogue"] = catalogue_learn.report_section(ctx)
    tmp = ctx.novelty_report + ".tmp"; json.dump(rep, open(tmp, "w"), indent=1); os.replace(tmp, ctx.novelty_report)
    learning.save(ctx)
    info = {"unknown_titles": len(items), "pages": rep["pages"], "catalogue_version": rep["catalogue"]["catalogue_version"],
            "learn_groups": learned["groups"], "new_version": (learned["new_version"] or {}).get("version"), "unresolved": learned["unresolved"], "usd": learned["usd"]}
    return info
