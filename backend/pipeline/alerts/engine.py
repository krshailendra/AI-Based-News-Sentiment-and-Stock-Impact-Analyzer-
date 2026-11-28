"""Alert engine (spec 6.9).

relevance  = salience x link confidence (direct) or sector confidence x 0.6
             (sector exposure), as stored in story_affected.
confidence = 0.5 x calibrated P(large move) + 0.3 x analog agreement
             + 0.2 x extraction confidence. Without a trained impact model the
             weights are 0.6 analogs + 0.4 extraction, and the alert says so.
An alert fires when a non-routine story affects a watched stock (directly, or
by sector exposure if the watchlist allows it) or a watched sector, with
relevance >= ALERT_MIN_RELEVANCE and confidence >= the watchlist's threshold.
One alert per (story, target); later documents update it.
Every number in alert text is inserted by code, never written by the LLM.
"""
from __future__ import annotations

import datetime as dt
import logging
from collections import defaultdict
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
from sqlalchemy import delete, select

from app.config import PROCESSED_DIR, get_settings
from app.db import session_scope
from app.models import (
    Alert,
    Earnings,
    Event,
    ImpactPrediction,
    Security,
    Story,
    StoryAffected,
    StoryDocument,
    StorySentiment,
    Watchlist,
    Webhook,
    WebhookDelivery,
)
from app.timeutil import now_utc
from pipeline.impact.analogs import AnalogIndex, AnalogResult
from pipeline.impact.features import sector_group, size_bucket
from pipeline.impact.model import ImpactPredictor
from pipeline.llm.client import BudgetExhaustedError, LLMClient, LLMError, ValidationFailedError
from pipeline.llm.tasks import explain_alert
from pipeline.prices.calendar import TradingCalendar
from pipeline.study.event_day import map_event_day
from pipeline.study.event_study import load_market_data, market_model_event

log = logging.getLogger("alerts.engine")

WEIGHTS = {"impact": 0.5, "analogs": 0.3, "extraction": 0.2}
WEIGHTS_NO_MODEL = {"impact": 0.0, "analogs": 0.6, "extraction": 0.4}
NEUTRAL_AGREEMENT = 0.5              # used when analogs are too few to say anything
# Direction model cut-offs, from the 2025+ test year (large moves only): P(up) >= 0.58 -> 61% went up
# (n = 468); 0.50-0.58 -> 51% (n = 1,834), i.e. no signal; <= 0.45 -> 53% went down. Between the
# cut-offs the call falls back to clear news tone, else it is "unclear" rather than a coin flip.
P_UP_HIGH, P_UP_LOW = 0.58, 0.45
TONE_CUT = 0.15


SUE_CUT = 0.5     # results: |SUE| above this calls the direction. 2025+ test: sign matched CAR[0,+1] 56.8% (n=511)


def direction_call(p_up: float | None, sentiment_score: float | None,
                   sue: float | None = None) -> tuple[str | None, str]:
    """(direction, basis): the direction model when it is decisive, else the earnings surprise for
    results, else the day-0 news tone, else no directional edge (None, "unclear")."""
    if p_up is not None and p_up >= P_UP_HIGH:
        return "up", "model"
    if p_up is not None and p_up <= P_UP_LOW:
        return "down", "model"
    if sue is not None and abs(sue) > SUE_CUT:
        return ("up" if sue > 0 else "down"), "earnings_surprise"
    if sentiment_score is not None and abs(sentiment_score) > TONE_CUT:
        return ("up" if sentiment_score > 0 else "down"), "sentiment"
    return None, "unclear"
NOT_ALERTABLE = {"routine", "board_meeting_notice"}
DATASET = PROCESSED_DIR / "study" / "phase6" / "impact_dataset.parquet"
EVENT_WORDS = {
    "results": "reported quarterly results", "acquisition": "announced an acquisition", "merger": "announced a merger",
    "divestment": "announced a divestment", "management_change": "announced a management change",
    "auditor_resignation": "disclosed an auditor resignation", "order_win": "reported an order win",
    "credit_rating": "had a credit rating action", "dividend": "announced a dividend", "buyback": "announced a buyback",
    "bonus_split": "announced a bonus or split", "fundraise": "announced a fundraise", "pledge": "disclosed a pledge change",
    "insider_trade": "disclosed an insider trade", "regulatory_action": "faced a regulatory action",
    "litigation": "disclosed litigation", "capex_expansion": "announced capacity expansion",
    "operational_disruption": "reported an operational disruption", "guidance_update": "gave a business update",
    "macro_policy": "is exposed to a policy announcement",
}


def pct(x: float | None) -> str:
    return "n/a" if x is None else f"{x * 100:+.1f}%"


def fill(template: str, values: dict[str, str]) -> str:
    out = template
    for k, v in values.items():
        out = out.replace("{" + k + "}", v)
    return out


@dataclass
class AlertCounts:
    stories: int = 0
    candidates: int = 0
    created: int = 0
    updated: int = 0
    below_threshold: int = 0
    deliveries_queued: int = 0
    llm_explanations: int = 0
    latencies: list[float] = field(default_factory=list)


class AlertEngine:
    """Loads the heavy pieces (market data, impact model, analog history) once."""

    def __init__(self, use_llm: bool = True) -> None:
        self.cal = TradingCalendar.from_parquet()
        self.predictor = ImpactPredictor()
        hist = pd.read_parquet(DATASET) if DATASET.exists() else pd.DataFrame()
        self.analogs = AnalogIndex(hist, self.cal) if not hist.empty else None
        self.md = None
        self.client = None
        if use_llm:
            try:
                self.client = LLMClient()
            except LLMError as exc:
                log.warning("LLM unavailable for explanations (%s): template text only", exc)

    def _market(self):  # noqa: ANN202
        if self.md is None:
            self.md = load_market_data()
        return self.md

    def _pre_event(self, symbol: str, day0: dt.date) -> tuple[float | None, float | None, float | None]:
        """Pre-drift CAR[-5,-1], trailing volatility and average turnover, from sessions
        before day 0 only (the same definitions the impact model was trained on)."""
        md = self._market()
        s = md.sym_pos.get(symbol)
        if s is None:
            return None, None, None
        t0 = md.calendar.index(day0) if md.calendar.is_trading_day(day0) else len(md.calendar)
        r = np.append(md.ret[:, s], np.nan)          # one extra slot so a future day 0 still works
        m = np.append(md.mkt, np.nan)
        res = market_model_event(r, m, t0, len(r))
        hist = md.ret[max(0, t0 - 60):t0, s]
        hist = hist[np.isfinite(hist)]
        vol = float(hist.std()) if len(hist) >= 20 else None
        turn = md.turnover[max(0, t0 - 60):t0, s]
        turn = turn[np.isfinite(turn)]
        avg_turnover = float(turn.mean()) if len(turn) >= 20 else None
        return (None if isinstance(res, str) else res.pre_drift), vol, avg_turnover

    def _features(self, s, story: Story, symbol: str | None, link_kind: str, relevance: float,
                  industry: str | None, sent: StorySentiment | None) -> dict:
        dz = map_event_day(story.first_seen_at, self.cal)
        day0 = dz.day0 if dz else self.cal.last
        pre_drift, vol, turnover = self._pre_event(symbol, day0) if symbol else (None, None, None)
        conf = s.scalar(select(Event.extraction_confidence).where(Event.story_id == story.id)
                        .order_by(Event.extraction_confidence.desc()).limit(1)) or 0.0
        sue = None
        if story.primary_event_type == "results" and symbol:
            sue = s.scalar(select(Earnings.sue).where(Earnings.symbol == symbol, Earnings.sue.is_not(None),
                                                      Earnings.filed_at <= story.first_seen_at + dt.timedelta(hours=12),
                                                      Earnings.filed_at >= story.first_seen_at - dt.timedelta(days=3))
                           .order_by(Earnings.filed_at.desc()).limit(1))
        recent_n = len(s.scalars(select(StoryAffected.story_id).join(Story, Story.id == StoryAffected.story_id)
                                 .where(StoryAffected.symbol == symbol, StoryAffected.link_kind == "direct",
                                        Story.first_seen_at < story.first_seen_at,
                                        Story.first_seen_at >= story.first_seen_at - dt.timedelta(days=30))).all()) \
            if symbol else 0
        return {
            "event_type": story.primary_event_type or "untyped", "extraction_confidence": float(conf),
            "sentiment_label": (sent.day0_label if sent and sent.day0_label else "unknown"),
            "sentiment_prob": sent.day0_prob if sent else None, "sentiment_score": sent.day0_score if sent else None,
            "sue": sue, "has_sue": int(sue is not None), "first_source": story.first_source,
            "media_docs_at_first_seen": int(story.first_source != "filing"), "relevance": relevance,
            "link_kind": link_kind, "sector_group": sector_group(industry), "size_bucket": size_bucket(turnover),
            "pre_volatility": vol, "pre_drift": pre_drift, "intraday": int(bool(dz and dz.intraday)),
            "day_of_week": day0.weekday(), "recent_story_count": recent_n, "day0": day0,
        }

    def _explain(self, company: str, feats: dict, analog: dict, link: str,
                 use_llm: bool = True) -> tuple[str, str]:
        words = EVENT_WORDS.get(feats["event_type"], "has a new disclosure")
        if analog.get("enough"):
            values = {"n_analogs": f"{analog['n']}", "car_5_median": pct(analog["median_car_5"]),
                      "pct_positive": f"{analog['pct_positive'] * 100:.0f}%"}
        else:
            values = {}
        if use_llm and self.client is not None and values:
            try:
                text, res = explain_alert(self.client, {"company": company, "event_type": feats["event_type"],
                                                        "sentiment": feats["sentiment_label"], "link": link},
                                          [f"{{{k}}}" for k in values])
                return fill(text, values), res.method
            except (BudgetExhaustedError, ValidationFailedError, LLMError) as exc:
                log.info("explanation fell back to template: %s", exc)
        kind = (feats["event_type"] or "untyped").replace("_", " ")
        if link == "direct":
            lead = f"{company} {words}."
        elif link == "sector":
            lead = f"A {kind} story affects the {company.removeprefix('The ').removesuffix(' sector')} sector."
        else:
            lead = f"{company} is exposed through its sector to a {kind} story."
        if values:
            return (f"{lead} After {values['n_analogs']} similar past stories, the median market-adjusted return "
                    f"from the event day to five sessions later was {values['car_5_median']}, and "
                    f"{values['pct_positive']} were positive.", "template")
        return f"{lead} Too few similar past stories to show what usually happened.", "template"

    def run(self, since: dt.datetime | None = None, story_ids: list[int] | None = None,
            replay: bool = False, refresh_scores: bool = False) -> AlertCounts:
        """replay=True scores past stories (seed/demo): no latency figure and no webhook
        deliveries, since nothing was delivered live."""
        st = get_settings()
        ac = AlertCounts()
        with session_scope() as s:
            lists = s.scalars(select(Watchlist)).all()
            watch_sym, watch_sec = defaultdict(list), defaultdict(list)
            for w in lists:
                for it in w.items:
                    (watch_sym[it.symbol] if it.symbol else watch_sec[it.sector]).append(w)
            if not watch_sym and not watch_sec:
                log.info("no watchlist items: nothing to alert")
                return ac
            q = select(Story).where(Story.primary_event_type.is_not(None),
                                    Story.primary_event_type.not_in(NOT_ALERTABLE))
            if since is not None and refresh_scores:
                # a re-split can move a story's first-seen time earlier: rescore every alerted story
                q = q.where((Story.first_seen_at >= since) | Story.id.in_(select(Alert.story_id)))
            elif since is not None:
                q = q.where(Story.first_seen_at >= since)
            if story_ids:
                q = q.where(Story.id.in_(story_ids))
            stories = s.scalars(q).all()
            meta = {sym: (name, ind) for sym, name, ind in s.execute(select(Security.symbol, Security.name,
                                                                         Security.industry))}
            hooks = defaultdict(list)
            for h in s.scalars(select(Webhook).where(Webhook.active.is_(True))):
                hooks[h.user_id].append(h)
            for story in stories:
                ac.stories += 1
                affected = s.scalars(select(StoryAffected).where(StoryAffected.story_id == story.id)).all()
                sents = {(x.symbol, x.sector): x for x in
                         s.scalars(select(StorySentiment).where(StorySentiment.story_id == story.id))}
                event_id = s.scalar(select(Event.id).where(Event.story_id == story.id)
                                    .order_by(Event.extraction_confidence.desc()).limit(1))
                for a in affected:
                    target_lists = []
                    if a.symbol:
                        ind = meta.get(a.symbol, (None, None))[1]
                        for w in watch_sym.get(a.symbol, []):
                            if a.link_kind == "direct" or w.include_sector_exposure:
                                target_lists.append(w)
                        if a.link_kind == "direct":
                            target_lists += watch_sec.get(ind, [])
                    elif a.sector:
                        target_lists += watch_sec.get(a.sector, [])
                    if not target_lists or a.relevance < st.alert_min_relevance:
                        continue
                    ac.candidates += 1
                    link = a.link_kind if a.symbol else "sector"
                    industry = meta.get(a.symbol, (None, None))[1] if a.symbol else a.sector
                    sent = sents.get((a.symbol, None)) or sents.get((None, a.via_sector or a.sector))
                    feats = self._features(s, story, a.symbol, "direct" if link == "sector" else a.link_kind,
                                           a.relevance, industry, sent)
                    p_large = p_up = None
                    if self.predictor.ok and a.symbol:
                        pl, pu = self.predictor.predict(pd.DataFrame([feats]))
                        p_large, p_up = float(pl[0]), (float(pu[0]) if pu is not None else None)
                    score = feats["sentiment_score"]
                    direction, basis = direction_call(p_up, score, feats["sue"])
                    analog = (self.analogs.find(feats["event_type"], feats["link_kind"], feats["sector_group"],
                                                story.first_seen_at, score, feats["sue"], feats["size_bucket"],
                                                exclude_story=story.id).as_dict()
                              if self.analogs is not None else {"n": 0, "enough": False,
                                                                "message": "analog history not built yet"})
                    agree = None
                    if self.analogs is not None and analog.get("enough"):
                        agree = self.analogs.agreement(AnalogResult(analog["n"], True, story_ids=analog["story_ids"]),
                                                       direction)
                    weights = WEIGHTS if p_large is not None else WEIGHTS_NO_MODEL
                    parts = {"impact_prob": p_large, "p_up": p_up, "direction_basis": basis,
                             # tone shown to the user: day-0 (what the model used), else the latest known tone
                             "tone": (feats["sentiment_label"] if feats["sentiment_label"] != "unknown"
                                      else (sent.latest_label if sent else None)),
                             "tone_score": score if score is not None else (sent.latest_score if sent else None),
                             "tone_basis": ("day0" if feats["sentiment_label"] != "unknown"
                                            else ("latest" if sent and sent.latest_label else None)), "sue": feats["sue"],
                             "analog_agreement": agree,
                             "extraction_confidence": feats["extraction_confidence"], "weights": weights,
                             "impact_model": self.predictor.version if self.predictor.ok else None}
                    confidence = round(weights["impact"] * (p_large or 0.0)
                                       + weights["analogs"] * (agree if agree is not None else NEUTRAL_AGREEMENT)
                                       + weights["extraction"] * feats["extraction_confidence"], 4)
                    # each watchlist sets its own bar (default ALERT_MIN_CONFIDENCE); the lowest one applies
                    if not refresh_scores and confidence < min(w.min_confidence for w in target_lists):
                        ac.below_threshold += 1
                        continue
                    company = meta.get(a.symbol, (a.sector, None))[0] if a.symbol else f"The {a.sector} sector"
                    existing = s.scalar(select(Alert).where(Alert.story_id == story.id, Alert.symbol == a.symbol,
                                                            Alert.sector == (None if a.symbol else a.sector)))
                    if refresh_scores:
                        # re-score: direction, confidence and evidence. The explanation is re-rendered from the
                        # template (no LLM call) so its numbers always match the analogs shown beside it;
                        # times and status are kept.
                        if existing is not None:
                            explanation, method = self._explain(company, feats, analog, link, use_llm=False)
                            for k, v in {"relevance": a.relevance, "confidence": confidence, "confidence_parts": parts,
                                         "direction": direction, "analogs": analog, "explanation": explanation,
                                         "explanation_method": method, "event_type": story.primary_event_type,
                                         "event_id": event_id}.items():
                                setattr(existing, k, v)
                            ac.updated += 1
                            s.commit()
                        continue
                    if replay and existing is not None:
                        continue          # replay is idempotent: keep what an earlier pass wrote
                    explanation, method = self._explain(company, feats, analog, link)
                    ac.llm_explanations += method == "llm"
                    values = {"relevance": a.relevance, "confidence": confidence, "confidence_parts": parts,
                              "direction": direction, "analogs": analog, "explanation": explanation,
                              "explanation_method": method, "event_type": story.primary_event_type,
                              "event_id": event_id}
                    if existing is None:
                        now = now_utc()
                        fs = story.first_seen_at if story.first_seen_at.tzinfo else story.first_seen_at.replace(tzinfo=dt.UTC)
                        alert = Alert(story_id=story.id, symbol=a.symbol, sector=None if a.symbol else a.sector,
                                      link_kind=link, status="new", first_alerted_at=fs if replay else now,
                                      latency_seconds=None if replay else round((now - fs).total_seconds(), 1),
                                      **values)
                        s.add(alert)
                        s.flush()
                        ac.created += 1
                        # commit per alert: the LLM client logs calls on its own connection, and an
                        # open write transaction here would lock it out (SQLite has one writer)
                        if replay:
                            s.commit()
                            continue
                        ac.latencies.append(alert.latency_seconds)
                        for w in {w.id: w for w in target_lists}.values():
                            for h in hooks.get(w.user_id, []):
                                s.add(WebhookDelivery(webhook_id=h.id, alert_id=alert.id, kind="alert"))
                                ac.deliveries_queued += 1
                        s.commit()
                    else:
                        for k, v in values.items():
                            setattr(existing, k, v)
                        existing.status = "updated"
                        ac.updated += 1
                        s.commit()
            if refresh_scores:
                # a re-split can leave an alert on a story that is no longer an event (its filing moved to
                # a new story, which gets its own alert): those alerts no longer qualify
                orphan = select(Alert.id).join(Story, Story.id == Alert.story_id).where(
                    Story.primary_event_type.is_(None) | Story.primary_event_type.in_(NOT_ALERTABLE))
                ids = list(s.scalars(orphan))
                if ids:
                    s.execute(delete(WebhookDelivery).where(WebhookDelivery.alert_id.in_(ids)))
                    s.execute(delete(Alert).where(Alert.id.in_(ids)))
                    s.commit()
                    log.info("removed %d alerts whose story is no longer an alertable event", len(ids))
        return ac

    def score_impact(self, since: dt.datetime | None = None, story_ids: list[int] | None = None) -> int:
        """Store the calibrated P(large move) and P(up) for every direct story-company pair
        (Nifty 500 - the model's training universe - typed or untyped, routine excluded), watched or not, so the news feed can rank by
        model impact. Same features as the alert path; known-at-first-seen only."""
        if not self.predictor.ok:
            log.info("no impact model installed: nothing scored")
            return 0
        n = 0
        with session_scope() as s:
            # untyped news is scored too: "untyped" is one of the model's training categories
            q = select(Story).where(Story.primary_event_type.is_(None)
                                    | Story.primary_event_type.not_in(NOT_ALERTABLE))
            if since is not None:
                q = q.where(Story.first_seen_at >= since)
            if story_ids:
                q = q.where(Story.id.in_(story_ids))
            universe = {sym: ind for sym, ind in s.execute(select(Security.symbol, Security.industry)
                                                           .where(Security.in_nifty500.is_(True)))}
            done = {(sid, sym) for sid, sym in s.execute(
                select(ImpactPrediction.story_id, ImpactPrediction.symbol)
                .where(ImpactPrediction.model_version == self.predictor.version))}
            for story in s.scalars(q):
                links = [a for a in s.scalars(select(StoryAffected).where(StoryAffected.story_id == story.id,
                                                                          StoryAffected.link_kind == "direct"))
                         if a.symbol in universe and (story.id, a.symbol) not in done]
                if not links:
                    continue
                sents = {x.symbol: x for x in s.scalars(select(StorySentiment).where(
                    StorySentiment.story_id == story.id, StorySentiment.symbol.is_not(None)))}
                rows = [self._features(s, story, a.symbol, "direct", a.relevance, universe[a.symbol],
                                       sents.get(a.symbol)) for a in links]
                pl, pu = self.predictor.predict(pd.DataFrame(rows))
                now = now_utc()
                for i, a in enumerate(links):
                    s.add(ImpactPrediction(story_id=story.id, symbol=a.symbol, p_large=float(pl[i]),
                                           p_up=float(pu[i]) if pu is not None else None,
                                           model_version=self.predictor.version, predicted_at=now))
                    n += 1
                s.commit()
        return n


def alert_payload(session, alert: Alert) -> dict:  # noqa: ANN001
    story = session.get(Story, alert.story_id)
    docs = session.execute(select(StoryDocument.document_id).where(StoryDocument.story_id == alert.story_id)).all()
    return {"type": "alert", "alert_id": alert.id, "story_id": alert.story_id, "symbol": alert.symbol,
            "sector": alert.sector, "link_kind": alert.link_kind, "event_type": alert.event_type,
            "relevance": alert.relevance, "confidence": alert.confidence, "direction": alert.direction,
            "explanation": alert.explanation, "analogs": alert.analogs,
            "first_seen_at": story.first_seen_at.isoformat() if story else None, "documents": len(docs),
            "disclaimer": "Not investment advice."}
