"""Gold-set evaluation (guideline 15): every reported metric comes from here.

Only human-confirmed gold labels, only the TEST split (dev is for thresholds).
Each metric carries the dataset, split, n, date range and method/model version,
with a 95% bootstrap CI when n < 1,000. Results go to data/reports/eval_<task>.json.
"""
from __future__ import annotations

import datetime as dt
import json
import logging
from collections import Counter
from pathlib import Path

import numpy as np

from app.config import DATA_DIR
from pipeline.gold import GOLD_DIR, QUEUE_DIR
from pipeline.nlp.events_rules import type_filing, type_media
from pipeline.nlp.models import ModelRegistry, predict_proba
from pipeline.nlp.sentiment import predict_sentiment

log = logging.getLogger("evaluate")
REPORT_DIR = DATA_DIR / "reports"
N_BOOT, SEED = 2000, 20240101


def load_gold(task: str, split: str = "test") -> list[dict]:
    """Queue items joined with the latest human decision; skipped items dropped."""
    queue_path, gold_path = QUEUE_DIR / f"{task}.jsonl", GOLD_DIR / f"{task}.jsonl"
    if not queue_path.exists() or not gold_path.exists():
        return []
    items = {json.loads(x)["item_id"]: json.loads(x) for x in queue_path.read_text(encoding="utf-8").splitlines() if x.strip()}
    latest: dict[str, dict] = {}
    for line in gold_path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            rec = json.loads(line)
            latest[rec["item_id"]] = rec
    out = []
    for iid, rec in latest.items():
        if rec.get("skipped") or rec.get("split") != split or iid not in items:
            continue
        out.append({**items[iid], "gold": rec["label"], "gold_fields": rec.get("fields"),
                    "prelabel_accepted": rec.get("prelabel_accepted")})
    return out


def macro_f1(y_true: list[str], y_pred: list[str]) -> tuple[float, dict]:
    labels = sorted(set(y_true) | set(y_pred))
    per = {}
    for lab in labels:
        tp = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == lab and p == lab)
        fp = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t != lab and p == lab)
        fn = sum(1 for t, p in zip(y_true, y_pred, strict=True) if t == lab and p != lab)
        prec = tp / (tp + fp) if tp + fp else 0.0
        rec = tp / (tp + fn) if tp + fn else 0.0
        f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
        per[lab] = {"precision": round(prec, 4), "recall": round(rec, 4), "f1": round(f1, 4), "n": tp + fn}
    present = [lab for lab in labels if per[lab]["n"] > 0]
    return (float(np.mean([per[lab]["f1"] for lab in present])) if present else float("nan")), per


def bootstrap_ci(fn, y_true: list[str], y_pred: list[str]) -> tuple[float, float] | None:
    n = len(y_true)
    if n < 2 or n >= 1000:
        return None
    rng = np.random.default_rng(SEED)
    stats = []
    yt, yp = np.array(y_true, dtype=object), np.array(y_pred, dtype=object)
    for _ in range(N_BOOT):
        idx = rng.integers(0, n, n)
        stats.append(fn(list(yt[idx]), list(yp[idx]))[0])
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return round(float(lo), 4), round(float(hi), 4)


def ece(probs: list[float], correct: list[bool], bins: int = 10) -> float:
    p, c = np.array(probs), np.array(correct, dtype=float)
    edges = np.linspace(0, 1, bins + 1)
    total = 0.0
    for lo, hi in zip(edges[:-1], edges[1:], strict=True):
        m = (p > lo) & (p <= hi)
        if m.any():
            total += m.mean() * abs(c[m].mean() - p[m].mean())
    return float(total)


def _confusion(y_true: list[str], y_pred: list[str]) -> dict:
    labels = sorted(set(y_true) | set(y_pred))
    grid = {t: dict.fromkeys(labels, 0) for t in labels}
    for t, p in zip(y_true, y_pred, strict=True):
        grid[t][p] += 1
    return {"labels": labels, "matrix": [[grid[t][p] for p in labels] for t in labels]}


def _summary(name: str, items: list[dict], preds: list[str], extra: dict | None = None) -> dict:
    y = [i["gold"] for i in items]
    f1, per = macro_f1(y, preds)
    by_source = {}
    for src in sorted({i["source"] for i in items}):
        idx = [k for k, i in enumerate(items) if i["source"] == src]
        f, _ = macro_f1([y[k] for k in idx], [preds[k] for k in idx])
        by_source[src] = {"n": len(idx), "macro_f1": round(f, 4)}
    return {"method": name, "n": len(items), "macro_f1": round(f1, 4), "ci95": bootstrap_ci(macro_f1, y, preds),
            "accuracy": round(float(np.mean([a == b for a, b in zip(y, preds, strict=True)])), 4) if y else None,
            "per_class": per, "by_source": by_source, "confusion": _confusion(y, preds), **(extra or {})}


def evaluate_events() -> dict:
    items = load_gold("events", "test")
    if not items:
        return {"task": "events", "status": "no gold test labels yet"}
    out = {"task": "events", "split": "test", "n": len(items),
           "prelabel_acceptance": round(float(np.mean([bool(i.get("prelabel_accepted")) for i in items])), 4)}

    def rule_label(i: dict) -> str:
        hits = type_filing(i.get("category"), i["title"]) if i["source"] in ("nse_announcement", "bse_announcement") else type_media(i["title"])
        return hits[0].event_type.value if hits and hits[0].confidence >= 0.8 else "none"

    rules = [rule_label(i) for i in items]
    covered = [k for k, r in enumerate(rules) if r != "none"]
    out["rules"] = _summary("rules", [items[k] for k in covered], [rules[k] for k in covered],
                            {"coverage": round(len(covered) / len(items), 4)})
    llm = [i.get("prelabel") or "none" for i in items]
    out["llm_prelabel"] = _summary("llm (pre-label shown to the labeller)", items, llm)
    m = ModelRegistry.get().load("event_classifier")
    if m is not None:
        probs = predict_proba(m, [f"[{i['source']}] {i.get('category') or ''} | {i['title']}\n{i.get('text', '')}"
                                  for i in items])
        preds = [max(p, key=p.get) for p in probs]
        conf = [max(p.values()) for p in probs]
        out["model"] = _summary(f"model {m.version}", items, preds,
                                {"ece": round(ece(conf, [a == b for a, b in zip(preds, [i['gold'] for i in items],
                                                                                 strict=True)]), 4)})
        cascade = [rules[k] if rules[k] != "none" else preds[k] for k in range(len(items))]
        out["cascade"] = _summary("cascade (rules, then model)", items, cascade)
    else:
        out["model"] = {"status": "event_classifier not installed"}
    return out


def evaluate_sentiment() -> dict:
    items = load_gold("sentiment", "test")
    if not items:
        return {"task": "sentiment", "status": "no gold test labels yet"}
    out = {"task": "sentiment", "split": "test", "n": len(items),
           "prelabel_acceptance": round(float(np.mean([bool(i.get("prelabel_accepted")) for i in items])), 4)}
    res = predict_sentiment([(i["source"], i["text"]) for i in items])
    preds = [r.label for r in res]
    correct = [p == i["gold"] for p, i in zip(preds, items, strict=True)]
    out["cascade"] = _summary(f"{res[0].method}{' ' + res[0].model_version if res[0].model_version else ''}",
                              items, preds, {"ece": round(ece([r.prob for r in res], correct), 4),
                                             "calibrated": res[0].calibrated})
    out["llm_prelabel"] = _summary("llm teacher (pre-label)", items, [i.get("prelabel") or "neutral" for i in items])
    out["majority_baseline"] = _summary("always the most common gold label", items,
                                        [Counter(i["gold"] for i in items).most_common(1)[0][0]] * len(items))
    return out


def _boot_stat(fn, n: int) -> tuple[float, float] | None:  # noqa: ANN001
    """95% bootstrap CI of fn(idx) over resampled item indices (n < 1,000 only)."""
    if n < 2 or n >= 1000:
        return None
    rng = np.random.default_rng(SEED)
    stats = [fn(rng.integers(0, n, n)) for _ in range(N_BOOT)]
    stats = [x for x in stats if x == x]
    if not stats:
        return None
    lo, hi = np.percentile(stats, [2.5, 97.5])
    return round(float(lo), 4), round(float(hi), 4)


def _symbols(raw: str | None) -> set[str]:
    import re

    return {t.upper() for t in re.split(r"[\s,;]+", raw or "") if t}


def evaluate_entities() -> dict:
    """Entity linking P/R: system's linked listed companies (from the DB now) vs the human list."""
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import DocumentEntity

    items = load_gold("entities", "test")
    if not items:
        return {"task": "entities", "status": "no gold test labels yet"}
    ids = [int(i["item_id"].split(":")[1]) for i in items]
    with session_scope() as s:
        pred = {d: set() for d in ids}
        for doc_id, sym in s.execute(select(DocumentEntity.document_id, DocumentEntity.symbol)
                                     .where(DocumentEntity.document_id.in_(ids), DocumentEntity.symbol.is_not(None))):
            pred[doc_id].add(sym)
    rows = [(pred[d], _symbols((i.get("gold_fields") or {}).get("companies")), i["source"]) for d, i in zip(ids, items, strict=True)]

    def pr(idx) -> tuple[float, float, float]:  # noqa: ANN001
        tp = sum(len(rows[k][0] & rows[k][1]) for k in idx)
        np_ = sum(len(rows[k][0]) for k in idx)
        ng = sum(len(rows[k][1]) for k in idx)
        p = tp / np_ if np_ else float("nan")
        r = tp / ng if ng else float("nan")
        f = 2 * p * r / (p + r) if p == p and r == r and p + r else float("nan")
        return p, r, f

    allidx = list(range(len(rows)))
    p, r, f = pr(allidx)
    by_source = {}
    for src in sorted({x[2] for x in rows}):
        idx = [k for k in allidx if rows[k][2] == src]
        ps, rs, fs = pr(idx)
        by_source[src] = {"n_docs": len(idx), "precision": round(ps, 4), "recall": round(rs, 4), "f1": round(fs, 4)}
    return {"task": "entities", "split": "test", "n_docs": len(rows),
            "n_gold_mentions": sum(len(x[1]) for x in rows), "n_predicted": sum(len(x[0]) for x in rows),
            "micro_precision": round(p, 4), "micro_recall": round(r, 4), "micro_f1": round(f, 4),
            "precision_ci95": _boot_stat(lambda idx: pr(idx)[0], len(rows)),
            "recall_ci95": _boot_stat(lambda idx: pr(idx)[1], len(rows)),
            "by_source": by_source, "unit": "unique listed company per document"}


def evaluate_sector() -> dict:
    """Sector tagging precision (gold != not_affected), recall via missed sectors, and sector-sentiment F1."""
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import SectorSentiment

    items = load_gold("sector", "test")
    if not items:
        return {"task": "sector", "status": "no gold test labels yet"}
    with session_scope() as s:
        sent = {(d, sec): lab for d, sec, lab in s.execute(
            select(SectorSentiment.document_id, SectorSentiment.sector, SectorSentiment.label))}
    tagged_ok = [i["gold"] != "not_affected" for i in items]
    missed = sum(len([x for x in ((i.get("gold_fields") or {}).get("missed_sectors") or "").split(",") if x.strip()])
                 for i in items)
    out = {"task": "sector", "split": "test", "n": len(items),
           "tag_precision": round(float(np.mean(tagged_ok)), 4),
           "tag_precision_ci95": _boot_stat(lambda idx: float(np.mean([tagged_ok[k] for k in idx])), len(items)),
           "missed_sectors_reported": missed,
           "tag_recall_lower_bound": round(sum(tagged_ok) / (sum(tagged_ok) + missed), 4) if sum(tagged_ok) + missed else None,
           "by_method": {m: {"n": sum(1 for i in items if i.get("tag_method") == m),
                             "precision": round(float(np.mean([i["gold"] != "not_affected" for i in items
                                                               if i.get("tag_method") == m])), 4)}
                         for m in sorted({i.get("tag_method") for i in items})}}
    affected = [i for i in items if i["gold"] != "not_affected"]
    preds = [sent.get((int(i["item_id"].split("|")[0].split(":")[1]), i["sector"])) or "neutral" for i in affected]
    if affected:
        out["sentiment"] = _summary("sector sentiment (as stored; neutral when none)", affected, preds)
        out["sentiment"]["n_without_prediction"] = sum(
            1 for i in affected if (int(i["item_id"].split("|")[0].split(":")[1]), i["sector"]) not in sent)
    return out


def evaluate_fusion() -> dict:
    """Story fusion P/R on gold pairs: system (same story in the DB now) and the cosine rule at each threshold."""
    from sqlalchemy import select

    from app.config import get_settings
    from app.db import session_scope
    from app.models import StoryDocument

    out: dict = {"task": "fusion"}
    dev, test = load_gold("fusion", "dev"), load_gold("fusion", "test")
    if not test:
        return {"task": "fusion", "status": "no gold test labels yet"}
    ids = sorted({i[k] for i in dev + test for k in ("doc_a", "doc_b")})
    with session_scope() as s:
        story = dict(s.execute(select(StoryDocument.document_id, StoryDocument.story_id)
                               .where(StoryDocument.document_id.in_(ids))).all())

    def prf(gold: list[bool], pred: list[bool]) -> dict:
        tp = sum(g and p for g, p in zip(gold, pred, strict=True))
        fp = sum((not g) and p for g, p in zip(gold, pred, strict=True))
        fn = sum(g and (not p) for g, p in zip(gold, pred, strict=True))
        p = tp / (tp + fp) if tp + fp else float("nan")
        r = tp / (tp + fn) if tp + fn else float("nan")
        return {"precision": round(p, 4), "recall": round(r, 4),
                "f1": round(2 * p * r / (p + r), 4) if p == p and r == r and p + r else None, "tp": tp, "fp": fp, "fn": fn}

    def system(i: dict) -> bool:
        a, b = story.get(i["doc_a"]), story.get(i["doc_b"])
        return a is not None and a == b

    thr_now = get_settings().fusion_threshold
    grid = [round(x, 2) for x in np.arange(0.45, 0.90, 0.025)]
    if dev:
        gd = [i["gold"] == "same_story" for i in dev]
        sweep = {t: prf(gd, [i["similarity"] >= t for i in dev]) for t in grid}
        best = max(sweep, key=lambda t: sweep[t]["f1"] or -1)
        out["dev"] = {"n": len(dev), "best_threshold_by_f1": best, "best": sweep[best], "configured": thr_now}
    gt = [i["gold"] == "same_story" for i in test]
    out["test"] = {"n": len(test), "positives": sum(gt),
                   "system": prf(gt, [system(i) for i in test]),
                   "cosine_at_configured_threshold": {"threshold": thr_now, **prf(gt, [i["similarity"] >= thr_now
                                                                                      for i in test])}}
    if dev:
        t = out["dev"]["best_threshold_by_f1"]
        out["test"]["cosine_at_dev_best_threshold"] = {"threshold": t, **prf(gt, [i["similarity"] >= t for i in test])}
    out["note"] = ("pairs were sampled near the threshold (similarity 0.45-0.88), so P/R describe the hard cases, "
                   "not all pairs")
    return out


def evaluate_relevance() -> dict:
    """Affected-stock relevance vs human ratings: Spearman rho and AUC (affected vs not)."""
    from scipy.stats import spearmanr
    from sklearn.metrics import roc_auc_score
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import StoryAffected

    items = load_gold("relevance", "test")
    if not items:
        return {"task": "relevance", "status": "no gold test labels yet"}
    with session_scope() as s:
        rel = {(sid, sym): r for sid, sym, r in s.execute(
            select(StoryAffected.story_id, StoryAffected.symbol, StoryAffected.relevance)
            .where(StoryAffected.story_id.in_([i["story_id"] for i in items])))}
    order = {"not_affected": 0, "somewhat_affected": 1, "strongly_affected": 2}
    rows = [(rel.get((i["story_id"], i["symbol"])), order[i["gold"]], i.get("link_kind")) for i in items]
    rows = [r for r in rows if r[0] is not None]
    x, y = [r[0] for r in rows], [r[1] for r in rows]
    out = {"task": "relevance", "split": "test", "n": len(rows)}
    if len(set(y)) > 1:
        rho = spearmanr(x, y).statistic
        out["spearman_rho"] = round(float(rho), 4)
        out["spearman_ci95"] = _boot_stat(lambda idx: float(spearmanr([x[k] for k in idx], [y[k] for k in idx]).statistic),
                                          len(rows))
        aff = [v > 0 for v in y]
        if len(set(aff)) > 1:
            out["auc_affected"] = round(float(roc_auc_score(aff, x)), 4)
    out["mean_relevance_by_gold"] = {lab: {"n": sum(1 for v in y if v == k),
                                           "mean": round(float(np.mean([a for a, b in zip(x, y, strict=True) if b == k])), 4)
                                           if any(b == k for b in y) else None}
                                     for lab, k in order.items()}
    out["by_link_kind"] = {kind: {"n": sum(1 for r in rows if r[2] == kind),
                                  "share_affected": round(float(np.mean([r[1] > 0 for r in rows if r[2] == kind])), 4)}
                           for kind in sorted({r[2] for r in rows})}
    return out


def evaluate_search() -> dict:
    """Search on pooled human judgements: P@5 and MRR per mode (unjudged results count as not relevant)."""
    from pipeline.search import search

    items = load_gold("search", "test")
    if not items:
        return {"task": "search", "status": "no gold test labels yet"}
    judged: dict[int, dict[int, bool]] = {}
    queries: dict[int, str] = {}
    for i in items:
        judged.setdefault(i["query_index"], {})[i["document_id"]] = i["gold"] == "relevant"
        queries[i["query_index"]] = i["query"]
    out = {"task": "search", "split": "test", "n_queries": len(judged), "n_judgements": len(items),
           "relevant_judgements": sum(i["gold"] == "relevant" for i in items)}
    for mode in ("keyword", "semantic", "hybrid"):
        p5, rr, unjudged = [], [], 0
        for k, q in queries.items():
            hits, _ = search(q, mode=mode, limit=5)
            rel = [judged[k].get(h["document_id"]) for h in hits]
            unjudged += sum(1 for r in rel if r is None)
            flags = [bool(r) for r in rel]
            p5.append(sum(flags) / 5)
            rr.append(next((1 / (n + 1) for n, f in enumerate(flags) if f), 0.0))
        out[mode] = {"p_at_5": round(float(np.mean(p5)), 4), "mrr": round(float(np.mean(rr)), 4),
                     "p_at_5_ci95": _boot_stat(lambda idx, v=p5: float(np.mean([v[j] for j in idx])), len(p5)),
                     "unjudged_in_top5": unjudged}
    return out


TASKS = {"events": evaluate_events, "sentiment": evaluate_sentiment, "entities": evaluate_entities,
         "sector": evaluate_sector, "fusion": evaluate_fusion, "relevance": evaluate_relevance,
         "search": evaluate_search}


def run(task: str) -> dict:
    result = TASKS[task]()
    result["generated_at"] = dt.datetime.now(dt.UTC).isoformat(timespec="seconds")
    result["annotators"] = annotators("events" if task == "fields" else task)
    if any("AI annotator" in k for k in result["annotators"]):
        result["gold_note"] = ("Reference labels by an AI annotator (a large language model), blind to the system's "
                               "predictions, not human-verified. Treat as an independent second opinion, not "
                               "ground truth; a human spot-check of a sample is recommended.")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    Path(REPORT_DIR / f"eval_{task}.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    return result


# -- field accuracy (spec 4b acquisitions/mergers/divestments, 4c management changes) ----------------
FIELD_TASK_TYPES = {"acquisition", "merger", "divestment", "management_change"}


def _fval(v):  # noqa: ANN001, ANN202
    """System fields carry {value, quote[, unit]}; gold fields are plain values or {value, unit}."""
    if isinstance(v, dict):
        if "unit" in v and v.get("value") is not None:
            from app.schemas.event_fields import UNIT_MULTIPLIER

            return float(v["value"]) * UNIT_MULTIPLIER.get(v["unit"], 1)
        return v.get("value")
    return v


def _field_match(name: str, gold, pred) -> bool:  # noqa: ANN001
    if gold is None or pred is None:
        return False
    if name in ("stake_pct",):
        return abs(float(gold) - float(pred)) <= 0.5
    if name == "consideration":
        return abs(float(gold) - float(pred)) <= 0.02 * max(abs(float(gold)), 1.0)
    if name in ("role", "action", "counterparty_listed"):
        return str(gold).lower() == str(pred).lower()
    if name == "effective_date":
        return str(gold)[:10] == str(pred)[:10]
    from rapidfuzz import fuzz

    return fuzz.token_set_ratio(str(gold).lower(), str(pred).lower()) >= 85


def evaluate_fields() -> dict:
    """Per-field accuracy of LLM-extracted fields against the human-checked gold fields.
    Only gold items labelled with a field-bearing type and only fields the gold states (non-null)."""
    from sqlalchemy import select

    from app.db import session_scope
    from app.models import Event

    items = [i for i in load_gold("events", "test") + load_gold("events", "dev")
             if i["gold"] in FIELD_TASK_TYPES and i.get("gold_fields")]
    if not items:
        return {"task": "fields", "status": "no gold field labels yet"}
    ids = [int(i["item_id"].split(":")[1]) for i in items]
    with session_scope() as s:
        sys_fields = {}
        for doc_id, et, fields in s.execute(select(Event.document_id, Event.event_type, Event.fields)
                                            .where(Event.document_id.in_(ids), Event.fields.is_not(None))):
            sys_fields[(doc_id, et)] = fields
    per: dict[str, dict] = {}
    covered = 0
    for i, doc_id in zip(items, ids, strict=True):
        pred = sys_fields.get((doc_id, i["gold"]))
        if pred is None:
            continue
        covered += 1
        for name, gv in i["gold_fields"].items():
            g = _fval(gv)
            if g is None:
                continue
            p = _fval(pred.get(name))
            d = per.setdefault(name, {"gold_values": 0, "correct": 0, "wrong": 0, "missing": 0})
            d["gold_values"] += 1
            if p is None:
                d["missing"] += 1
            elif _field_match(name, g, p):
                d["correct"] += 1
            else:
                d["wrong"] += 1
    for d in per.values():
        d["accuracy"] = round(d["correct"] / d["gold_values"], 4) if d["gold_values"] else None
    tot = sum(d["gold_values"] for d in per.values())
    return {"task": "fields", "split": "dev+test (fields are not tuned on)", "n_gold_items": len(items),
            "n_with_system_fields": covered, "per_field": per,
            "overall_accuracy": round(sum(d["correct"] for d in per.values()) / tot, 4) if tot else None,
            "note": "items without extracted text (media headlines) or without a run of extract-fields are not "
                    "covered; coverage is n_with_system_fields / n_gold_items"}


TASKS["fields"] = evaluate_fields


def annotators(task: str) -> dict:
    """Who produced the gold decisions (shown with every metric)."""
    path = GOLD_DIR / f"{task}.jsonl"
    if not path.exists():
        return {}
    latest = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.strip():
            r = json.loads(line)
            latest[r["item_id"]] = r.get("labeler", "unknown")
    return dict(Counter(latest.values()))
