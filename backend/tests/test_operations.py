"""Operational behaviour over time: the daily price append, staleness detection, catch-up after
downtime, seed-install guards, and search degrading to keyword results."""
import datetime as dt

import pandas as pd
import pytest

import worker
from app import config
from app.timeutil import IST
from pipeline import live
from pipeline import search as search_engine
from pipeline.prices.adjust import apply_adjustment
from pipeline.prices.incremental import unadjust


def _prices():
    days = [dt.date(2026, 11, d) for d in (23, 24, 25, 26, 27)]
    rows = []
    for d, close in zip(days, [100.0, 102.0, 51.0, 52.0, 53.0], strict=True):   # 1:1 bonus from the 25th
        rows.append({"symbol": "ABC", "series": "EQ", "date": d, "open": close, "high": close, "low": close,
                     "close": close, "prev_close": close, "volume": 1000, "deliv_qty": 500})
    return pd.DataFrame(rows)


def test_unadjust_is_the_exact_inverse_of_the_adjustment():
    raw = _prices()
    factors = pd.DataFrame([{"symbol": "ABC", "ex_date": dt.date(2026, 11, 25), "effective_date": dt.date(2026, 11, 25),
                             "kind": "bonus", "subject": "Bonus 1:1", "text_factor": 2.0, "observed_jump": 2.0,
                             "factor": 2.0, "status": "applied"}])
    adj = apply_adjustment(raw, factors)
    assert adj.loc[adj["date"] == dt.date(2026, 11, 24), "close"].item() == 51.0     # back-adjusted
    back = unadjust(adj, factors)
    pd.testing.assert_series_equal(back["close"].reset_index(drop=True), raw["close"], check_names=False)
    assert back["volume"].tolist() == raw["volume"].tolist()
    again = apply_adjustment(back.reset_index(drop=True), factors)
    assert (again["close"] - adj["close"]).abs().max() < 1e-12


@pytest.mark.parametrize(("now", "last", "stale"), [
    (dt.datetime(2026, 11, 28, 10, 0, tzinfo=IST), dt.date(2026, 11, 27), False),   # Saturday: Friday is current
    (dt.datetime(2026, 12, 1, 10, 0, tzinfo=IST), dt.date(2026, 11, 27), True),     # Tuesday morning: Monday missing
    (dt.datetime(2026, 12, 1, 10, 0, tzinfo=IST), dt.date(2026, 11, 30), False),
    (dt.datetime(2026, 12, 1, 20, 0, tzinfo=IST), dt.date(2026, 11, 30), True),     # after 19:30 today's close is due
])
def test_stale_prices(monkeypatch, now, last, stale):
    monkeypatch.setattr("pipeline.prices.incremental.last_stored_session", lambda: last)
    assert worker.stale_prices(now) is stale


def test_catch_up_fetches_missed_days_and_widens_fusion_lookback(monkeypatch):
    last = dt.datetime.now(dt.UTC) - dt.timedelta(days=5)
    calls = {}
    monkeypatch.setattr(live, "latest_filing_time", lambda: last)

    class R:
        days, new_docs, failed_days = 6, 40, []

    monkeypatch.setattr("pipeline.announcements.ingest_range", lambda a, b: calls.setdefault("range", (a, b)) and R())
    monkeypatch.setattr(live, "live_cycle", lambda **kw: calls.setdefault("cycle", kw) or {})
    live.catch_up()
    assert calls["range"][0] == last.date()
    assert calls["cycle"]["lookback"] >= dt.timedelta(days=6)


def test_live_cycle_does_not_run_twice_at_once(monkeypatch):
    assert live._cycle_lock.acquire(blocking=False)
    try:
        assert live.live_cycle() == {"skipped": "another live cycle is running"}
    finally:
        live._cycle_lock.release()


def test_seed_install_keeps_full_history_study_and_model(monkeypatch, tmp_path):
    marker = tmp_path / ".seed_install"
    marker.write_text("x")
    monkeypatch.setattr(config, "SEED_MARKER", marker)
    called = []
    monkeypatch.setattr("pipeline.cli.main", lambda argv: called.append(argv[0]))
    monkeypatch.setattr(worker, "recent_results_symbols", lambda: [])
    monkeypatch.setattr("pipeline.search.embed_documents", lambda: 0)
    monkeypatch.setattr("pipeline.live.reset_engine", lambda: None)
    worker.evening()
    worker.weekly()
    assert "update-prices" in called and "run-alerts" in called
    assert "run-study" not in called and "train-impact" not in called


def test_hybrid_search_falls_back_to_keyword_when_the_embedder_is_unavailable(monkeypatch):
    monkeypatch.setattr(search_engine, "_allowed", lambda f: None)
    monkeypatch.setattr(search_engine, "keyword", lambda q, allowed: [(7, 1.0, "snip")])

    def boom(q, allowed):
        raise OSError("model download failed")

    monkeypatch.setattr(search_engine, "semantic", boom)
    hits, total = search_engine.search("order win", "hybrid")
    assert total == 1 and hits[0]["document_id"] == 7


def test_full_story_rebuilds_refuse_on_a_populated_database(capsys):
    from app.db import session_scope
    from app.models import Story
    from pipeline import cli

    with session_scope() as s:          # conftest gives every test its own empty SQLite file
        s.add(Story(first_seen_at=dt.datetime(2026, 11, 20, tzinfo=dt.UTC), first_source="filing",
                    time_precision="exact", coverage="filing_only", coverage_final=True))
    assert cli.main(["build-stories"]) == 2
    assert cli.main(["fuse-stories", "--full"]) == 2
    assert "deletes them all" in capsys.readouterr().err
    with session_scope() as s:
        assert s.query(Story).count() == 1


@pytest.mark.parametrize(("url", "ok"), [
    ("https://example.com/hook", True),
    ("http://example.com/hook", False),                 # https required
    ("https://localhost/x", False),
    ("https://127.0.0.1/x", False),
    ("https://10.0.0.5/x", False),
    ("https://169.254.169.254/latest/meta-data", False),   # cloud metadata endpoint
    ("https://[::1]/x", False),
    ("https://printer.local/x", False),
])
def test_webhook_urls_cannot_target_the_servers_own_network(url, ok):
    from pipeline.alerts.webhook import url_problem

    assert (url_problem(url, resolve=False) is None) is ok


def test_single_container_serves_the_dashboard_without_shadowing_the_api(monkeypatch, tmp_path):
    from fastapi.testclient import TestClient

    from app.main import create_app

    (tmp_path / "index.html").write_text("<div id=root></div>", encoding="utf-8")
    (tmp_path / "app.js").write_text("console.log(1)", encoding="utf-8")
    monkeypatch.setenv("STATIC_DIR", str(tmp_path))
    config.get_settings.cache_clear()
    try:
        c = TestClient(create_app())
        assert c.get("/alerts/12").text == "<div id=root></div>"        # client-side route
        assert c.get("/app.js").text == "console.log(1)"
        assert c.get("/../secret").text == "<div id=root></div>"       # no escape from the folder
        assert c.get("/healthz").json() == {"status": "ok"}
        assert c.get("/api/nope").status_code in (401, 404)              # API paths never get index.html
    finally:
        monkeypatch.delenv("STATIC_DIR")
        config.get_settings.cache_clear()


def test_lite_mode_is_off_by_default():
    assert config.Settings().lite_mode is False


@pytest.fixture
def lite(monkeypatch):
    monkeypatch.setenv("LITE_MODE", "1")
    config.get_settings.cache_clear()
    yield
    monkeypatch.delenv("LITE_MODE")
    config.get_settings.cache_clear()


def test_lite_mode_uses_the_rules_and_llm_fallback_instead_of_the_trained_models(lite):
    from pipeline.nlp.models import ModelRegistry

    reg = ModelRegistry()                      # a fresh registry, not the process-wide one
    assert reg.load("event_classifier") is None
    assert reg.status()["entity_sentiment"]["fallback"] == "rules + LLM"
    assert "lite" in reg.status()["entity_sentiment"]["reason"]


def test_lite_mode_turns_semantic_search_into_keyword_search(lite, monkeypatch):
    from pipeline.nlp import embeddings

    assert embeddings.available() is False
    monkeypatch.setattr(search_engine, "_allowed", lambda f: None)
    monkeypatch.setattr(search_engine, "keyword", lambda q, allowed: [(7, 1.0, "snip")])

    def must_not_run(q, allowed):
        raise AssertionError("semantic search must not run in lite mode")

    monkeypatch.setattr(search_engine, "semantic", must_not_run)
    for mode in ("semantic", "hybrid"):
        hits, total = search_engine.search("order win", mode)
        assert total == 1 and hits[0]["document_id"] == 7


def test_lite_mode_stores_no_new_vectors(lite, tmp_path):
    from pipeline.nlp.embeddings import EmbeddingStore

    store = EmbeddingStore(root=tmp_path)
    assert store.add({1: "TCS bags order"}) == 0 and not store.has(1)



def test_lite_snapshot_skips_the_watchlist_backfill(lite, monkeypatch):
    from app.services import accounts

    def must_not_load():
        raise AssertionError("the alert engine must not load in the online snapshot")

    monkeypatch.setattr(accounts, "warm_engine", must_not_load)
    assert accounts.backfill_alerts(["TCS"], []) == 0
