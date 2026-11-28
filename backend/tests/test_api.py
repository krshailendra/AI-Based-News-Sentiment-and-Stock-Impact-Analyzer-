"""API tests: auth, error shape, pagination bounds, story/alert views, watchlists,
webhooks, keyword search. Uses the isolated test database from conftest."""
import datetime as dt

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text

from app.config import get_settings
from app.db import session_scope
from app.main import create_app
from app.models import Alert, Document, DocumentEntity, Event, Security, Story, StoryAffected, StoryDocument
from pipeline.alerts.webhook import derive_secret, secret_hash

T0 = dt.datetime(2025, 3, 3, 5, 0, tzinfo=dt.UTC)


@pytest.fixture
def client():
    c = TestClient(create_app())
    c.headers.update({"X-API-Key": get_settings().api_key})
    return c


@pytest.fixture
def story_data():
    with session_scope() as s:
        s.add_all([Security(symbol="TCS", name="Tata Consultancy Services Limited", industry="Information Technology",
                            in_nifty500=True, exchanges="NSE,BSE"),
                   Security(symbol="INFY", name="Infosys Limited", industry="Information Technology",
                            in_nifty500=True, exchanges="NSE,BSE")])
        s.flush()
        st = Story(first_seen_at=T0, first_source="filing", first_filing_at=T0, coverage="both_filing_first",
                   coverage_final=True, time_precision="exact", primary_event_type="order_win")
        s.add(st)
        s.flush()
        d1 = Document(source="nse_announcement", source_group="filing", source_id="x1", title="TCS wins large deal",
                      published_at=T0, fetched_at=T0, status="new", filer_symbol="TCS")
        d2 = Document(source="rss", source_group="media", source_id="m1", title="TCS bags multi-year contract",
                      snippet="Tata Consultancy Services said it won a contract.", url="https://example.com/a",
                      published_at=T0 + dt.timedelta(hours=1), fetched_at=T0, status="new")
        s.add_all([d1, d2])
        s.flush()
        s.add_all([StoryDocument(story_id=st.id, document_id=d1.id), StoryDocument(story_id=st.id, document_id=d2.id),
                   DocumentEntity(document_id=d1.id, symbol="TCS", org_name="TCS", mention_type="filer", salience=1.0,
                                  link_confidence=1.0, is_listed=True),
                   StoryAffected(story_id=st.id, symbol="TCS", link_kind="direct", relevance=1.0),
                   StoryAffected(story_id=st.id, symbol="INFY", link_kind="sector_exposed", relevance=0.3,
                                 via_sector="Information Technology", turnover_rank=1)])
        ev = Event(document_id=d1.id, story_id=st.id, symbol="TCS", event_type="order_win", extraction_method="rule",
                   extraction_confidence=0.9, event_time=T0, event_day=T0.date(), intraday=True)
        s.add(ev)
        s.flush()
        a = Alert(event_id=ev.id, story_id=st.id, symbol="TCS", link_kind="direct", event_type="order_win",
                  relevance=1.0, confidence=0.62, confidence_parts={"analogs": 0.6, "extraction": 0.9},
                  first_alerted_at=T0, status="new")
        s.add(a)
        s.flush()
        conn = s.connection()
        conn.execute(text("CREATE VIRTUAL TABLE IF NOT EXISTS documents_fts USING fts5(title, body)"))
        return {"story": st.id, "event": ev.id, "alert": a.id, "docs": [d1.id, d2.id]}


def test_missing_api_key_returns_error_shape():
    r = TestClient(create_app()).get("/api/alerts")
    assert r.status_code == 401
    assert r.json() == {"error": {"code": "unauthorized", "message": "missing or invalid X-API-Key"}}


def test_wrong_api_key_rejected():
    r = TestClient(create_app()).get("/api/alerts", headers={"X-API-Key": "nope"})
    assert r.status_code == 401


def test_pagination_limit_is_bounded(client):
    r = client.get("/api/alerts", params={"limit": 101})
    assert r.status_code == 422
    assert r.json()["error"]["code"] == "validation_error"


def test_unknown_ids_give_404_error_shape(client):
    for path in ("/api/alerts/999", "/api/events/999", "/api/stories/999", "/api/stocks/NOPE"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert r.json()["error"]["code"] == "not_found"


def test_health_reports_llm_mode_and_counts(client, story_data):
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["llm_mode"] in ("mock", "live")
    assert body["counts"]["stories"] == 1
    assert "event_classifier" in body["models"]


def test_alert_list_and_detail(client, story_data):
    r = client.get("/api/alerts", params={"symbol": "tcs"})
    page = r.json()
    assert page["total"] == 1 and page["items"][0]["name"].startswith("Tata")
    assert page["items"][0]["headline"] == "TCS wins large deal"
    d = client.get(f"/api/alerts/{story_data['alert']}").json()
    assert d["confidence"] == 0.62 and d["story"]["id"] == story_data["story"]
    assert client.get("/api/alerts", params={"min_confidence": 0.9}).json()["total"] == 0


def test_story_timeline_and_affected_labels(client, story_data):
    d = client.get(f"/api/stories/{story_data['story']}").json()
    assert [x["source_group"] for x in d["timeline"]] == ["filing", "media"]
    labels = {a["symbol"]: a["label"] for a in d["affected"]}
    assert labels == {"TCS": "mentioned", "INFY": "sector exposure"}
    assert "filing came first" in d["coverage_note"]


def test_event_detail(client, story_data):
    d = client.get(f"/api/events/{story_data['event']}").json()
    assert d["event_type"] == "order_win" and d["document"]["filer_symbol"] == "TCS"
    assert d["entities"][0]["mention_type"] == "filer"


def test_stock_events_excludes_routine_by_default(client, story_data):
    r = client.get("/api/stocks/TCS/events").json()
    assert r["total"] == 1


def test_watchlist_lifecycle_is_scoped_by_user(client, story_data):
    r = client.post("/api/watchlists", params={"user_id": "u1"},
                    json={"name": "IT", "items": [{"symbol": "tcs"}, {"sector": "Information Technology"}]})
    assert r.status_code == 201
    wl = r.json()
    assert {(i["symbol"], i["sector"]) for i in wl["items"]} == {("TCS", None), (None, "Information Technology")}
    assert client.get("/api/watchlists", params={"user_id": "u2"}).json() == []
    assert client.get(f"/api/watchlists/{wl['id']}/items", params={"user_id": "u2"}).status_code == 404
    r = client.post(f"/api/watchlists/{wl['id']}/items", params={"user_id": "u1"}, json={"symbol": "INFY"})
    assert r.status_code == 201
    bad = client.post(f"/api/watchlists/{wl['id']}/items", params={"user_id": "u1"}, json={"symbol": "ZZZZ"})
    assert bad.status_code == 422 and bad.json()["error"]["code"] == "unknown_symbol"
    both = client.post(f"/api/watchlists/{wl['id']}/items", params={"user_id": "u1"},
                       json={"symbol": "TCS", "sector": "Information Technology"})
    assert both.status_code == 422
    assert client.delete(f"/api/watchlists/{wl['id']}/items/{r.json()['id']}", params={"user_id": "u1"}).status_code == 204
    assert client.delete(f"/api/watchlists/{wl['id']}", params={"user_id": "u1"}).status_code == 204
    assert client.get("/api/watchlists", params={"user_id": "u1"}).json() == []


def test_user_id_is_required_and_validated(client):
    assert client.get("/api/watchlists").status_code == 422
    assert client.get("/api/watchlists", params={"user_id": "a b;"}).status_code == 422


def test_webhook_secret_shown_once_and_only_hash_stored(client):
    r = client.post("/api/webhooks", params={"user_id": "u1"}, json={"url": "https://example.com/hook"})
    assert r.status_code == 201
    h = r.json()
    with session_scope() as s:
        from app.models import Webhook

        row = s.get(Webhook, h["id"])
        assert row.secret_hash == secret_hash(h["secret"])
        assert derive_secret(row.id, row.secret_nonce) == h["secret"]
    listed = client.get("/api/webhooks", params={"user_id": "u1"}).json()
    assert "secret" not in listed[0]
    t = client.post(f"/api/webhooks/{h['id']}/test", params={"user_id": "u1"})
    assert t.status_code == 202 and t.json()["kind"] == "test" and t.json()["status"] == "pending"
    assert client.post(f"/api/webhooks/{h['id']}/test", params={"user_id": "u2"}).status_code == 404
    assert client.delete(f"/api/webhooks/{h['id']}", params={"user_id": "u1"}).status_code == 204
    assert client.get("/api/webhooks", params={"user_id": "u1"}).json() == []


def test_webhook_rejects_non_http_url(client):
    r = client.post("/api/webhooks", params={"user_id": "u1"}, json={"url": "ftp://example.com"})
    assert r.status_code == 422


def test_keyword_search_with_filters(client, story_data):
    from pipeline.search import index_documents

    assert index_documents() == 2
    r = client.get("/api/search", params={"q": "contract", "mode": "keyword"}).json()
    assert r["total"] == 1 and r["items"][0]["document"]["source_group"] == "media"
    assert "[contract]" in r["items"][0]["snippet"]
    r = client.get("/api/search", params={"q": "TCS", "mode": "keyword", "source": "filing"}).json()
    assert [h["document"]["id"] for h in r["items"]] == [story_data["docs"][0]]
    assert r["items"][0]["event_types"] == ["order_win"]


def test_search_orders_newest_first_by_default(client, story_data):
    from pipeline.search import index_documents

    index_documents()
    r = client.get("/api/search", params={"q": "TCS", "mode": "keyword"}).json()
    when = [h["document"]["published_at"] for h in r["items"]]
    assert len(when) >= 2 and when == sorted(when, reverse=True)
    r = client.get("/api/search", params={"q": "TCS", "mode": "keyword", "sort": "relevance"})
    assert r.status_code == 200 and r.json()["total"] == len(when)
    assert client.get("/api/search", params={"q": "TCS", "sort": "oldest"}).status_code == 422


def test_search_query_cannot_inject_fts_syntax(client, story_data):
    from pipeline.search import fts_query

    assert fts_query('TCS" OR title:* NEAR(') == '"TCS" "OR" "title" "NEAR"'
    r = client.get("/api/search", params={"q": '") OR *', "mode": "keyword"})
    assert r.status_code == 200


def test_studies_without_a_run_say_so(client, tmp_path, monkeypatch):
    from app.services import studies

    monkeypatch.setattr(studies, "STUDY_DIR", tmp_path / "none")
    r = client.get("/api/studies/event-types").json()
    assert r["run"] is None and r["rows"] == []
    assert client.get("/api/studies/event-types/not_a_type").status_code == 422


def test_alert_feed_shows_only_what_the_users_watchlists_asked_for(client, story_data):
    assert client.get("/api/alerts", params={"user_id": "nobody"}).json()["total"] == 0
    r = client.post("/api/watchlists", params={"user_id": "u9"},
                    json={"name": "IT", "items": [{"symbol": "TCS"}], "min_relevance": 0.5, "min_confidence": 0.3})
    assert r.status_code == 201
    assert client.get("/api/alerts", params={"user_id": "u9"}).json()["total"] == 1      # TCS alert, conf 0.62
    client.post("/api/watchlists", params={"user_id": "u8"},
                json={"name": "strict", "items": [{"symbol": "TCS"}], "min_relevance": 0.5, "min_confidence": 0.8})
    assert client.get("/api/alerts", params={"user_id": "u8"}).json()["total"] == 0      # below its threshold
    client.post("/api/watchlists", params={"user_id": "u7"},
                json={"name": "sector", "items": [{"sector": "Information Technology"}]})
    assert client.get("/api/alerts", params={"user_id": "u7"}).json()["total"] == 1      # named company of the sector
    assert client.get("/api/alerts").json()["total"] == 1                                 # no user: everything


def test_watchlist_writes_are_committed_before_the_response(client, story_data):
    """The alert back-fill runs as a background task with its own session: it must see the new item."""
    from app.db import session_scope
    from app.models import WatchlistItem

    w = client.post("/api/watchlists", params={"user_id": "u5"}, json={"name": "x", "items": []}).json()
    client.post(f"/api/watchlists/{w['id']}/items", params={"user_id": "u5"}, json={"symbol": "INFY"})
    with session_scope() as s:       # a separate session, like the background task's
        assert s.query(WatchlistItem).filter_by(watchlist_id=w["id"], symbol="INFY").count() == 1


def test_deletes_are_visible_to_the_next_read(client, story_data):
    w = client.post("/api/watchlists", params={"user_id": "u4"}, json={"name": "gone", "items": []}).json()
    assert client.delete(f"/api/watchlists/{w['id']}", params={"user_id": "u4"}).status_code == 204
    assert client.get("/api/watchlists", params={"user_id": "u4"}).json() == []
